"""Stage 10 DeathAdder V2 Pro (007D/007C, v2.05.01_r1 Dev2, PAW3399) offline Unicorn verification.
Verifies:
  - Case 0: Sensor INIT (0x22004) + all 3 mode-switch paths (mode=4,1,2 in 0x22DBC) 100% zero-drift vs stock
  - Case 1..9: Full 0B:86 WRITE/READ/invalid/bad-XOR/QUERY/CLEAR/replay(0D:48 RMW)/16-slot/passthrough
Offline Unicorn simulation only. No real hardware or flashing claims.
"""
from __future__ import annotations

import argparse
import hashlib
import io
from pathlib import Path
import struct
import subprocess
import sys
import zipfile

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_SP,
)

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from sfx_utils import (
    ZIP_LEN_OFFSET,
    ZIP_START_OFFSET,
    decode_ihex,
    parse_dotnet_resources,
    resolve_stock_exe,
    resolve_tool,
)

OFFICIAL_EXE = resolve_stock_exe("DAV2PRO_STOCK", "DeathAdderV2Pro_007D007C_FirmwareUpdater_v2.05.01_r1.exe")
ZIG_EXE = resolve_tool("ZIG_EXE", "zig")

BASE = 0x00026000
SIZE = 0x30E14
SP_INIT = 0x2000FD28

DISPATCH_ENTRY = 0x0004944C
REQ_FLAG = 0x20003081
PKT_BUF = 0x20003B64

HOOK_CALL_SITE = 0x000494CA
STOCK_0B_HANDLER = 0x00049A60

STOCK_SPI_READ = 0x00050790
STOCK_SPI_WRITE = 0x000507E4

INIT_START = 0x00028004
INIT_END = 0x000282F8
MODE_SWITCHER = 0x00028DBC
MODE_TAIL_BL_SITES = (0x00028DDE, 0x00028E0A, 0x00028E36)

PERSIST_RAM = 0x2003F000
MAGIC1 = 0x44325032
MAGIC2 = 0xBBCDADCD


def load_dev2() -> bytes:
    raw = OFFICIAL_EXE.read_bytes()
    zlen, = struct.unpack_from("<Q", raw, ZIP_LEN_OFFSET)
    zf = zipfile.ZipFile(io.BytesIO(raw[ZIP_START_OFFSET : ZIP_START_OFFSET + zlen]), "r")
    ents = parse_dotnet_resources(zf.read("DeviceUpdater.resources"))
    dev2 = decode_ihex(ents, "Dev2FWLine")
    assert len(dev2) == SIZE, f"Unexpected Dev2 size: {len(dev2):#x}"
    return dev2


def encode_bl(src: int, dst: int) -> bytes:
    off = dst - (src + 4)
    assert -(1 << 24) <= off < (1 << 24) and (off & 1) == 0
    s = (off >> 24) & 1
    i1 = (off >> 23) & 1
    i2 = (off >> 22) & 1
    j1 = (1 ^ i1) ^ s
    j2 = (1 ^ i2) ^ s
    imm10 = (off >> 12) & 0x3FF
    imm11 = (off >> 1) & 0x7FF
    return struct.pack("<HH", 0xF000 | (s << 10) | imm10, 0xD000 | (j1 << 13) | (j2 << 11) | imm11)


def compile_combined(c_name: str, out_name: str) -> tuple[bytes, dict[bytes, int]]:
    src = HERE / c_name
    obj = HERE / f".{out_name}.o"
    out = HERE / out_name
    cmd = [
        str(ZIG_EXE), "cc",
        "-target", "thumb-freestanding-eabi",
        "-mcpu=cortex_m4",
        "-Oz", "-ffreestanding", "-fno-builtin", "-fno-exceptions", "-fno-unwind-tables",
        "-c", str(src), "-o", str(obj),
    ]
    subprocess.run(cmd, check=True)
    elf = obj.read_bytes()
    obj.unlink(missing_ok=True)
    e_shoff, = struct.unpack_from("<I", elf, 32)
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", elf, 46)
    shdrs = [struct.unpack_from("<10I", elf, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    shstr = elf[shdrs[e_shstrndx][4] : shdrs[e_shstrndx][4] + shdrs[e_shstrndx][5]]

    def sname(off: int) -> bytes:
        return shstr[off : shstr.index(b"\x00", off)]

    text = None
    for sh in shdrs:
        nm = sname(sh[0])
        if nm == b".text":
            text = elf[sh[4] : sh[4] + sh[5]]
        elif nm.startswith(b".rel.text") and sh[5] > 0:
            raise AssertionError(f"Unexpected relocation in {c_name}")
    assert text and len(text) > 0
    syms: dict[bytes, int] = {}
    for sh in shdrs:
        if sh[1] == 2:
            strtab = elf[shdrs[sh[6]][4] : shdrs[sh[6]][4] + shdrs[sh[6]][5]]
            for off in range(0, sh[5], 16):
                st_name, st_val, _, _, _, _ = struct.unpack_from("<IIIBBH", elf, sh[4] + off)
                nm = strtab[st_name : strtab.index(b"\x00", st_name)]
                if nm in (b"overlay", b"post_mode_tail"):
                    syms[nm] = st_val & ~1
    assert b"overlay" in syms and b"post_mode_tail" in syms
    out.write_bytes(text)
    return text, syms


def trace_fn_unicorn(
    img: bytes,
    start_addr: int,
    ram_writes: dict[int, bytes] | None = None,
    persist_bytes: bytes | None = None,
    sensor_init: dict | None = None,
) -> tuple[list[tuple[int, int]], dict]:
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(0x00000000, 0x80000)
    uc.mem_map(0x20000000, 0x40000)
    uc.mem_write(BASE, img)
    if ram_writes:
        for a, b in ram_writes.items():
            uc.mem_write(a, b)
    if persist_bytes:
        uc.mem_write(PERSIST_RAM, persist_bytes)
    uc.reg_write(UC_ARM_REG_SP, SP_INIT)
    STOP_ADDR = 0x2000FF00
    uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)

    sensor = dict(sensor_init or {})
    cur_bank = [0]
    spi_log: list[tuple[int, int]] = []

    def hook_code(u, addr, size, _):
        if addr == STOP_ADDR:
            u.emu_stop()
            return
        if addr == STOCK_SPI_WRITE:
            reg = u.reg_read(UC_ARM_REG_R0) & 0xFF
            val = u.reg_read(UC_ARM_REG_R1) & 0xFF
            spi_log.append((reg, val))
            if reg == 0x7F:
                cur_bank[0] = val
            else:
                sensor[(cur_bank[0], reg)] = val
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return
        if addr == STOCK_SPI_READ:
            reg = u.reg_read(UC_ARM_REG_R0) & 0xFF
            u.reg_write(UC_ARM_REG_R0, sensor.get((cur_bank[0], reg), 0x00))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return

    uc.hook_add(UC_HOOK_CODE, hook_code)
    uc.emu_start(start_addr | 1, STOP_ADDR, count=50000)
    return spi_log, sensor


def build_patched_image(stock_img: bytes) -> tuple[bytes, dict, bytes, bytes]:
    blob_code, syms = compile_combined("hook_0b86_dav2pro.c", "hook_0b86_dav2pro.thumb")

    init_pairs, _ = trace_fn_unicorn(stock_img, INIT_START)
    n = len(init_pairs)
    assert n == 94, f"Unexpected INIT pair count: {n}"

    data_va = (INIT_START + 22 + 3) & ~3
    adr_pc = (INIT_START + 2 + 4) & ~3
    adr_imm = (data_va - adr_pc) >> 2
    buf = bytearray()
    buf += struct.pack("<H", 0xB530)                  # push {r4, r5, lr}
    buf += struct.pack("<H", 0xA400 | adr_imm)        # adr r4, data
    buf += struct.pack("<H", 0x2500 | n)              # movs r5, #n
    buf += struct.pack("<H", 0x7820)                  # ldrb r0, [r4, #0]
    buf += struct.pack("<H", 0x7861)                  # ldrb r1, [r4, #1]
    buf += struct.pack("<H", 0x3402)                  # adds r4, #2
    buf += encode_bl(INIT_START + 12, STOCK_SPI_WRITE)
    buf += struct.pack("<H", 0x3D01)                  # subs r5, #1
    buf += struct.pack("<H", 0xD1F8)                  # bne +6
    buf += struct.pack("<H", 0xBD30)                  # pop {r4, r5, pc}
    if INIT_START + len(buf) < data_va:
        buf += struct.pack("<H", 0xBF00)
    for r, v in init_pairs:
        buf += bytes([r, v])

    cave_base = (INIT_START + len(buf) + 3) & ~3
    cave_hook = cave_base + syms[b"overlay"]
    cave_replay = cave_base + syms[b"post_mode_tail"]
    cave_end = cave_base + len(blob_code)
    assert cave_end <= INIT_END, f"Cave overflow: {cave_end:#x} > {INIT_END:#x}"

    mut = bytearray(stock_img)
    assert mut[HOOK_CALL_SITE - BASE : HOOK_CALL_SITE - BASE + 4] == encode_bl(HOOK_CALL_SITE, STOCK_0B_HANDLER)
    for site in MODE_TAIL_BL_SITES:
        assert mut[site - BASE : site - BASE + 4] == encode_bl(site, STOCK_SPI_WRITE), f"mode tail drift @ {site:#x}"

    mut[INIT_START - BASE : INIT_END - BASE] = bytes(INIT_END - INIT_START)
    mut[INIT_START - BASE : INIT_START - BASE + len(buf)] = buf
    mut[cave_base - BASE : cave_base - BASE + len(blob_code)] = blob_code
    mut[HOOK_CALL_SITE - BASE : HOOK_CALL_SITE - BASE + 4] = encode_bl(HOOK_CALL_SITE, cave_hook)
    for site in MODE_TAIL_BL_SITES:
        mut[site - BASE : site - BASE + 4] = encode_bl(site, cave_replay)

    info = {
        "cave_base": cave_base,
        "cave_hook": cave_hook,
        "cave_replay": cave_replay,
        "spare_total": INIT_END - cave_base,
        "spare_left": INIT_END - cave_end,
    }
    return bytes(mut), info, blob_code, b""


def make_pkt(cmd_class: int, cmd_id: int, args: bytes, data_size: int | None = None, bad_xor: bool = False) -> bytes:
    pkt = bytearray(90)
    pkt[0] = 0x00
    pkt[1] = 0x1F
    pkt[5] = len(args) if data_size is None else data_size
    pkt[6] = cmd_class
    pkt[7] = cmd_id
    pkt[8 : 8 + len(args)] = args
    x = 0
    for b in pkt[2:88]:
        x ^= b
    pkt[88] = (x ^ 0xFF) if bad_xor else x
    return bytes(pkt)


def run_dispatch(img: bytes, pkt: bytes, persist_bytes: bytes | None = None, sensor_init: dict | None = None, readback_override: dict | None = None) -> tuple[bytes, list[tuple[int, int]], bytes, dict, bool]:
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(0x00000000, 0x80000)
    uc.mem_map(0x20000000, 0x40000)
    uc.mem_write(BASE, img)
    uc.mem_write(REQ_FLAG, b"\x01")
    uc.mem_write(PKT_BUF, pkt)
    if persist_bytes:
        uc.mem_write(PERSIST_RAM, persist_bytes)
    uc.reg_write(UC_ARM_REG_SP, SP_INIT)
    STOP_ADDR = 0x2000FF00
    uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)

    sensor = dict(sensor_init or {})
    cur_bank = [0]
    spi_log: list[tuple[int, int]] = []
    stock_0b_called = [False]

    def hook_code(u, addr, size, _):
        if addr == STOP_ADDR:
            u.emu_stop()
            return
        if addr == STOCK_0B_HANDLER:
            stock_0b_called[0] = True
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return
        if addr == STOCK_SPI_WRITE:
            reg = u.reg_read(UC_ARM_REG_R0) & 0xFF
            val = u.reg_read(UC_ARM_REG_R1) & 0xFF
            spi_log.append((reg, val))
            if reg == 0x7F:
                cur_bank[0] = val
            else:
                sensor[(cur_bank[0], reg)] = val
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return
        if addr == STOCK_SPI_READ:
            reg = u.reg_read(UC_ARM_REG_R0) & 0xFF
            rb_ov = readback_override or {}
            u.reg_write(UC_ARM_REG_R0, rb_ov.get((cur_bank[0], reg), sensor.get((cur_bank[0], reg), 0x00)))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return

    uc.hook_add(UC_HOOK_CODE, hook_code)
    uc.emu_start(DISPATCH_ENTRY | 1, STOP_ADDR, count=50000)
    resp = bytes(uc.mem_read(PKT_BUF, 90))
    ram = bytes(uc.mem_read(PERSIST_RAM, 128))
    assert bytes(uc.mem_read(REQ_FLAG, 1)) == b"\x00"
    return resp, spi_log, ram, sensor, stock_0b_called[0]


def verify_xor(resp: bytes) -> bool:
    x = 0
    for b in resp[2:88]:
        x ^= b
    return resp[88] == x


def main() -> None:
    global OFFICIAL_EXE, ZIG_EXE
    ap = argparse.ArgumentParser(description="Offline Unicorn verification for DeathAdder V2 Pro 0B:86")
    ap.add_argument("--official", default=None, help="Path to stock DeathAdder V2 Pro updater EXE")
    ap.add_argument("--zig", default=None, help="Path to zig executable (or set ZIG_EXE)")
    args = ap.parse_args()
    if args.official:
        OFFICIAL_EXE = Path(args.official)
    if args.zig:
        ZIG_EXE = Path(args.zig)
    stock = load_dev2()
    patched, info, blob_code, _ = build_patched_image(stock)
    print(f"COMPILED hook_0b86_dav2pro.c (-Oz): {len(blob_code)}/{info['spare_total']} B @ 0x{info['cave_base']:X} (overlay=0x{info['cave_hook']:X}, replay=0x{info['cave_replay']:X}, spare_left={info['spare_left']} B) sha256={hashlib.sha256(blob_code).hexdigest()}")

    mode_var_addr, = struct.unpack_from("<I", stock, 0x28E44 - BASE)

    # Case 0: INIT + all 3 mode-switch paths (mode=4,1,2) zero-drift vs stock
    l1, s1 = trace_fn_unicorn(stock, INIT_START)
    l2, s2 = trace_fn_unicorn(patched, INIT_START)
    assert l1 == l2 and s1 == s2, "INIT drift!"
    for mv in (4, 1, 2):
        ml1, ms1 = trace_fn_unicorn(stock, MODE_SWITCHER, ram_writes={mode_var_addr: bytes([mv])})
        ml2, ms2 = trace_fn_unicorn(patched, MODE_SWITCHER, ram_writes={mode_var_addr: bytes([mv])})
        assert ml1 == ml2 and ms1 == ms2, f"Mode {mv} drift!"
    print("PASS Case 0: Sensor INIT + all 3 mode-switch paths (4,1,2) SPI traces 100% byte-for-byte identical to stock")

    # Case 1: op=1 WRITE
    resp, lg, ram, sens, called = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([1, 0x0D, 0x48, 0x00])))
    assert not called and resp[0] == 2 and verify_xor(resp) and resp[8:12] == bytes([0xAA, 0x0D, 0x48, 0x00])
    assert lg == [(0x7F, 0x0D), (0x48, 0x00), (0x7F, 0)] and sens[(0x0D, 0x48)] == 0x00
    assert struct.unpack_from("<IIII", ram, 0) == (MAGIC1, MAGIC2, 1, 0x0D4800)
    print("PASS Case 1: 0B:86 op=1 WRITE 0D:48=0x00 via 0x0004944C (status=2, 0xAA, valid XOR, D2P2 RAM persisted)")

    # Case 2: op=2 READ
    r1, lg1, ram1, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([2, 0x0D, 0x48, 0])), sensor_init={(0x0D, 0x48): 0xDD})
    assert r1[0] == 2 and verify_xor(r1) and r1[8:12] == bytes([0xAA, 0x0D, 0x48, 0xDD]) and lg1 == [(0x7F, 0x0D), (0x7F, 0)]
    assert struct.unpack_from("<I", ram1, 0)[0] == 0
    r2, lg2, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([2, 0, 0x10, 0])), sensor_init={(0, 0x10): 0x3C})
    assert r2[0] == 2 and r2[8:12] == bytes([0xAA, 0, 0x10, 0x3C]) and lg2 == []
    print("PASS Case 2: 0B:86 op=2 READ (bank 0x0D + bank 0 no-bank-switch, never persisted)")

    # Case 3: 8 invalid inputs
    for args, dsz in [
        (bytes([0, 0, 0, 0]), 4), (bytes([5, 0, 0, 0]), 4),
        (bytes([1, 0x19, 0x10, 1]), 4), (bytes([1, 0, 0x7F, 1]), 4),
        (bytes([1, 0, 0x80, 1]), 4), (bytes([2, 0xFF, 0x10, 0]), 4),
        (bytes([1, 0, 0x10, 1]), 3), (bytes([1, 0, 0x10, 1]), 5),
    ]:
        ri, lgi, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, args, data_size=dsz))
        assert ri[0] == 5 and verify_xor(ri) and lgi == []
    print("PASS Case 3: 8 invalid 0B:86 inputs rejected (status=5, 0 SPI TX)")

    # Case 4: bad XOR
    rx, lgx, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([1, 0x0D, 0x48, 0]), bad_xor=True))
    assert rx[0] == 3 and lgx == []
    print("PASS Case 4: bad XOR packet rejected at 0x00049508 (status=3, 0 SPI TX)")

    # Case 5: QUERY & CLEAR
    rq, lgq, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([4, 0, 0, 0])), persist_bytes=ram)
    assert rq[0] == 2 and rq[8:12] == bytes([0xAA, 0, 0, 1]) and lgq == []
    rc, lgc, ram_clr, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([3, 0, 0, 0])), persist_bytes=ram)
    assert rc[0] == 2 and rc[8:12] == bytes([0xAA, 0, 0, 0]) and lgc == []
    rq2, _, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([4, 0, 0, 0])), persist_bytes=ram_clr)
    assert rq2[11] == 0
    print("PASS Case 5: 0B:86 op=4 QUERY (1->0) & op=3 CLEAR (status=2, 0xAA, 0 SPI TX)")

    # Case 6: All 3 mode-switch paths replay 0D:48 masked RMW (0xDD -> 0xDC)
    entries = [(0x0D, 0x48, 0x00), (0x05, 0x51, 0x77)]
    ram_m = bytearray(128)
    struct.pack_into("<III", ram_m, 0, MAGIC1, MAGIC2, len(entries))
    for i, (b, r, v) in enumerate(entries):
        struct.pack_into("<I", ram_m, 12 + i * 4, (b << 16) | (r << 8) | v)
    for mv in (4, 1, 2):
        _, s = trace_fn_unicorn(patched, MODE_SWITCHER, ram_writes={mode_var_addr: bytes([mv])}, persist_bytes=bytes(ram_m))
        assert s[(0x0D, 0x48)] == 0xDC and s[(0x05, 0x51)] == 0x77
    print("PASS Case 6: All 3 mode-switch paths replay 0D:48 masked RMW (0xDD->0xDC) & 05:51=0x77")

    # Case 7: CLEAR disables replay
    _, s_stk = trace_fn_unicorn(stock, MODE_SWITCHER, ram_writes={mode_var_addr: bytes([1])})
    _, s_clr = trace_fn_unicorn(patched, MODE_SWITCHER, ram_writes={mode_var_addr: bytes([1])}, persist_bytes=ram_clr)
    assert s_clr == s_stk
    print("PASS Case 7: op=3 CLEAR disables replay cleanly (mode 1 restores exact stock 0D:48=0xDD)")

    # Case 8: 16-slot full table & upsert
    ram16 = bytearray(128)
    struct.pack_into("<III", ram16, 0, MAGIC1, MAGIC2, 16)
    for i in range(16):
        struct.pack_into("<I", ram16, 12 + i * 4, (5 << 16) | ((0x10 + i) << 8) | i)
    rf, lgf, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([1, 5, 0x50, 0x99])), persist_bytes=bytes(ram16))
    assert rf[0] == 3 and rf[8] == 0xEE and lgf == []
    ru, _, ram16u, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([1, 5, 0x15, 0x77])), persist_bytes=bytes(ram16))
    assert ru[0] == 2 and ru[8:12] == bytes([0xAA, 5, 0x15, 0x77])
    assert struct.unpack_from("<I", ram16u, 12 + 5 * 4)[0] == 0x051577
    print("PASS Case 8: 16-slot full table returns status=3/0xEE (0 SPI TX) while existing-key upsert succeeds")

    # Case 9: stock 0x0B passthrough
    for cid in (0x01, 0x04, 0x05, 0x81, 0x85):
        r, lg, _, _, called = run_dispatch(patched, make_pkt(0x0B, cid, bytes([0, 0, 0, 0])))
        assert called and r[0] == 2 and lg == []
    print("PASS Case 9: 5 stock 0x0B commands pass through cleanly to 0x00049A61")
    assert b"qimosakuyu" not in blob_code, "Plaintext author leaked in blob_code!"
    r1f, lg1f, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([0x1F]) + bytes(16)))
    assert r1f[0] == 2 and r1f[8] == 0xAA and r1f[9:25] == b'SY\x01Bqimosakuyu\xf6G' and lg1f == [] and verify_xor(r1f)
    r1f_short, lg1f_s, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([0x1F, 0, 0, 0])))
    assert r1f_short[0] == 5 and lg1f_s == []
    print("PASS Case 10: 0B:86 op=0x1F auth fingerprint (modelId=0x42) + short-len rejection + zero plaintext")
    # Case 11: 0xDD readback mismatch fails closed, restores Bank 0, leaves persist RAM untouched
    r_dd, lg_dd, ram_dd, _, _ = run_dispatch(
        patched,
        make_pkt(0x0B, 0x86, bytes([1, 0x0D, 0x48, 0x55])),
        persist_bytes=ram,
        readback_override={(0x0D, 0x48): 0xCC},
    )
    assert r_dd[0] == 3 and r_dd[8] == 0xDD and verify_xor(r_dd)
    assert lg_dd == [(0x7F, 0x0D), (0x48, 0x55), (0x7F, 0x00)]
    assert ram_dd == ram
    print("PASS Case 11: 0B:86 op=1 readback mismatch returns status=3/0xDD, restores Bank 0, persist RAM untouched")
    print("PASS ALL STAGE 10 DAV2PRO DISPATCH (12/12): 100% green (offline Unicorn simulation only, no real hardware)")


if __name__ == "__main__":
    main()
