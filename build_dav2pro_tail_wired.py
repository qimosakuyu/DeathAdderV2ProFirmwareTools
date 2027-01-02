"""Offline Tail-Flash XIP Wired SOF Late-Read builder for Razer DeathAdder V2 Pro (007D/007C, v2.05.01_r1).

Builds cleanly on top of build_dav2pro_exe_offline.py / test_dav2pro_dispatch.py WITHOUT modifying
hook_0b86_dav2pro.c or Dev1 (wireless receiver):
  1. Builds the verified 200,212 B 0B:86 + TX power Dev2 image (0x00026000..0x00056E14).
  2. Compiles wired_lateread_dav2pro.c linked at XIP Tail Flash 0x00057000 (4 KB page-aligned
     blank Flash after stock END 0x00056E14; state RAM @ 0x20020000 above SP_INIT=0x2000FD28).
  3. Patches ONLY one 4-byte call site in Dev2:
       - 0x0003CE26: BL 0x000425F0 (stock motion_poll) -> BL 0x00057000 (dav2pro_wired_lateread_hook)
  4. Re-serializes DeviceUpdater.resources (.NET Resource v2), updating modified stock IHEX lines,
     appending 16-byte IHEX records for 0x00057000.. (tail engine), updating Dev2FWLineNum,
     and verifying via Windows .NET ResourceReader + Dev1 byte-for-byte SHA-256 identity.

Strictly offline: never runs any vendor updater and never touches hardware.
physical_flash_verified = False.
"""
from __future__ import annotations

import os
import argparse
import hashlib
import io
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
GH_VFT = HERE.parent / "gh-vft"
for p in (str(HERE), str(GH_VFT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_dav2pro_exe_offline as bd
import test_dav2pro_dispatch as td
from sfx_utils import ZIP_LEN_OFFSET, ZIP_START_OFFSET, calc_pe_checksum, decode_ihex, parse_dotnet_resources
from tail_flash_resources import (
    TYPE_INT32,
    TYPE_STRING,
    append_dev2_tail_blocks,
    make_ihex_record,
    parse_resources_v2,
    serialize_resources_v2,
    verify_with_dotnet_reader,
)

BASE = td.BASE  # 0x00026000
SIZE = td.SIZE  # 0x30E14 (end = 0x00056E14)
STOCK_END = BASE + SIZE  # 0x00056E14
TAIL_FLASH_BASE = 0x00057000
SAFE_TAIL_MAX = 0x000E0000

MOTION_POLL_CALL_VA = 0x0003CE26
STOCK_MOTION_POLL_VA = 0x000425F0

STOCK_VER = bd.STOCK_VER  # "2.05.01"
GATE_VER = bd.UPGRADE_GATE_VER  # "2.99.00"
DEFAULT_OFFICIAL_EXE = Path(os.environ.get("RAZER_OFFICIAL_DIR", ".")) / "DeathAdderV2Pro_007D007C_FirmwareUpdater_v2.05.01_r1.exe"
DEFAULT_OUT_EXE = HERE / "DeathAdderV2Pro_v2.99.00_tail_wired_preview.exe"


def _find_arm_tool(name: str) -> str:
    hit = shutil.which(name)
    if hit:
        return hit
    candidates = [
        Path(r"C:\Program Files (x86)\Arm GNU Toolchain arm-none-eabi\14.2 rel1\bin") / f"{name}.exe",
        Path(r"C:\Program Files (x86)\Arm GNU Toolchain arm-none-eabi\13.3 rel1\bin") / f"{name}.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    raise FileNotFoundError(f"ARM toolchain binary not found: {name}")


def encode_thumb_bl(from_va: int, to_va: int) -> bytes:
    diff = to_va - (from_va + 4)
    if diff % 2 != 0 or not (-(1 << 24) <= diff < (1 << 24)):
        raise ValueError(f"Thumb BL out of range: 0x{from_va:08X} -> 0x{to_va:08X}")
    imm24 = diff & 0x1FFFFFF
    S = (imm24 >> 24) & 1
    I1 = (imm24 >> 23) & 1
    I2 = (imm24 >> 22) & 1
    J1 = (1 - I1) ^ S
    J2 = (1 - I2) ^ S
    imm10 = (imm24 >> 12) & 0x3FF
    imm11 = (imm24 >> 1) & 0x7FF
    hw1 = 0xF000 | (S << 10) | imm10
    hw2 = 0xD000 | (J1 << 13) | (1 << 12) | (J2 << 11) | imm11
    return struct.pack("<HH", hw1, hw2)


def compile_tail_engine() -> bytes:
    gcc = _find_arm_tool("arm-none-eabi-gcc")
    objcopy = _find_arm_tool("arm-none-eabi-objcopy")
    c_src = HERE / "wired_lateread_dav2pro.c"
    ld_src = HERE / "wired_lateread_dav2pro.ld"
    with tempfile.TemporaryDirectory() as td_dir:
        elf = Path(td_dir) / "tail.elf"
        bin_path = Path(td_dir) / "tail.bin"
        subprocess.run(
            [
                gcc,
                "-mcpu=cortex-m4",
                "-mthumb",
                "-Os",
                "-ffreestanding",
                "-fno-builtin",
                "-fno-exceptions",
                "-fno-unwind-tables",
                "-nostdlib",
                "-Wall",
                "-Wextra",
                f"-T{ld_src}",
                str(c_src),
                "-o",
                str(elf),
            ],
            check=True,
        )
        subprocess.run([objcopy, "-O", "binary", str(elf), str(bin_path)], check=True)
        blob = bin_path.read_bytes()
    if len(blob) % 4 != 0:
        blob += b"\xFF" * (4 - (len(blob) % 4))
    assert 64 <= len(blob) <= 0x1000, f"Unexpected tail size: {len(blob)}"
    assert TAIL_FLASH_BASE + len(blob) <= SAFE_TAIL_MAX
    return blob


def build_combined_images(stock_dev2: bytes) -> tuple[bytes, bytes]:
    assert len(stock_dev2) == SIZE, f"Unexpected stock Dev2 size: 0x{len(stock_dev2):X}"
    # 1. Start from verified 0B:86 unlock image
    base_patched, _, _, _ = td.build_patched_image(stock_dev2)
    patched = bytearray(base_patched)
    # 2. Apply internal version v2.99.00 & +8 dBm TX power
    ver_off = bd.INTERNAL_VER_VA - BASE
    assert patched[ver_off : ver_off + 3] == bd.INTERNAL_VER_STOCK, "internal ver mismatch"
    patched[ver_off : ver_off + 3] = bd.INTERNAL_VER_PATCHED
    tx_off = bd.TXPOWER_PATCH_VA - BASE
    assert patched[tx_off : tx_off + 2] == b"\x04\x20", "txpower site mismatch"
    patched[tx_off : tx_off + 2] = b"\x08\x20"

    # 3. Compile Tail-Flash XIP engine
    tail_blob = compile_tail_engine()

    # 4. Patch single 4-byte call site at 0x0003CE26: BL 0x000425F0 -> BL 0x00057000
    call_off = MOTION_POLL_CALL_VA - BASE
    expected_bl = encode_thumb_bl(MOTION_POLL_CALL_VA, STOCK_MOTION_POLL_VA)
    actual_bl = bytes(patched[call_off : call_off + 4])
    assert actual_bl == expected_bl, f"Call site mismatch @ 0x{MOTION_POLL_CALL_VA:08X}: {actual_bl.hex()} != {expected_bl.hex()}"
    patched[call_off : call_off + 4] = encode_thumb_bl(MOTION_POLL_CALL_VA, TAIL_FLASH_BASE)
    return bytes(patched), tail_blob


def sha256_dev1(entries: dict) -> str:
    h = hashlib.sha256()
    dev1_keys = sorted(
        k for k in entries
        if k.startswith("Dev1FWLine") or k in ("Dev1FWLineNum", "DevFWVer1")
    )
    for k in dev1_keys:
        h.update(f"{k}={entries[k]}\n".encode("utf-8"))
    return h.hexdigest()


def build_exe(official_exe: Path, out_exe: Path) -> dict:
    raw = official_exe.read_bytes()
    if out_exe.resolve() == official_exe.resolve():
        raise ValueError("Refusing to overwrite official stock updater EXE")

    orig_zip_len, = struct.unpack_from("<Q", raw, ZIP_LEN_OFFSET)
    stub = raw[:ZIP_START_OFFSET]
    zf_in = zipfile.ZipFile(io.BytesIO(raw[ZIP_START_OFFSET : ZIP_START_OFFSET + orig_zip_len]), "r")
    res_names = [n for n in zf_in.namelist() if n.endswith(".resources")]
    assert len(res_names) == 1, f"Expected 1 .resources file, found {res_names}"
    res_name = res_names[0]
    old_res_bytes = zf_in.read(res_name)

    # Decode stock Dev2 bytes
    old_entries_sfx = parse_dotnet_resources(old_res_bytes)
    stock_dev2 = bytes(decode_ihex(old_entries_sfx, "Dev2FWLine"))
    dev2_patched, tail_blob = build_combined_images(stock_dev2)

    # Parse .resources v2 for full re-serialization
    header, entries = parse_resources_v2(old_res_bytes)
    dev1_hash_before = sha256_dev1(entries)

    ver_tc, ver_val = entries["DevFWVer2"]
    assert ver_tc == TYPE_STRING and ver_val == STOCK_VER, f"Unexpected DevFWVer2: {ver_val}"
    entries["DevFWVer2"] = (TYPE_STRING, GATE_VER)

    line_items = sorted(
        (int(k[10:]), k, entries[k][1])
        for k in entries
        if k.startswith("Dev2FWLine") and k[10:].isdigit()
    )
    old_dev2_num = len(line_items)
    assert entries["Dev2FWLineNum"] == (TYPE_INT32, old_dev2_num)

    cur_base = 0
    updated_lines = 0
    for _, key, raw_line in line_items:
        s = raw_line.strip()
        rec = bytes.fromhex(s[1:])
        n, addr, kind, payload = rec[0], int.from_bytes(rec[1:3], "big"), rec[3], rec[4:-1]
        if kind == 4:
            cur_base = int.from_bytes(payload, "big") << 16
            continue
        if kind == 2:
            cur_base = int.from_bytes(payload, "big") << 4
            continue
        if kind != 0:
            continue
        va = cur_base + addr
        if BASE <= va < BASE + len(dev2_patched):
            np = dev2_patched[va - BASE : va - BASE + n]
            if np != payload:
                entries[key] = (TYPE_STRING, make_ihex_record(addr, 0x00, np))
                updated_lines += 1

    new_entries = append_dev2_tail_blocks(
        entries,
        [(TAIL_FLASH_BASE, tail_blob)],
        safe_min=STOCK_END,
        safe_max=SAFE_TAIL_MAX,
    )
    new_dev2_num = new_entries["Dev2FWLineNum"][1]
    added_lines = new_dev2_num - old_dev2_num

    dev1_hash_after = sha256_dev1(new_entries)
    assert dev1_hash_before == dev1_hash_after, "Dev1 wireless receiver hash changed!"

    new_res_bytes = serialize_resources_v2(header, new_entries)
    verify_with_dotnet_reader(
        new_res_bytes,
        {"COUNT": len(new_entries), "DEV2NUM": new_dev2_num},
    )

    # Rebuild ZIP + SFX PE
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf_out:
        for info in zf_in.infolist():
            data = new_res_bytes if info.filename == res_name else zf_in.read(info.filename)
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.compress_type = info.compress_type
            zi.external_attr = info.external_attr
            zf_out.writestr(zi, data)
    zip_bytes = buf.getvalue()

    out_mut = bytearray(stub + zip_bytes)
    struct.pack_into("<Q", out_mut, ZIP_LEN_OFFSET, len(zip_bytes))
    pe_off = struct.unpack_from("<I", out_mut, 0x3C)[0]
    struct.pack_into("<I", out_mut, pe_off + 0x58, 0)
    struct.pack_into("<I", out_mut, pe_off + 0x58, calc_pe_checksum(bytes(out_mut)))
    out_exe.write_bytes(bytes(out_mut))

    return {
        "out_exe": str(out_exe),
        "out_size": len(out_mut),
        "out_sha256": hashlib.sha256(out_mut).hexdigest(),
        "tail_va": f"0x{TAIL_FLASH_BASE:08X}",
        "tail_end": f"0x{TAIL_FLASH_BASE + len(tail_blob):08X}",
        "tail_size": len(tail_blob),
        "updated_lines": updated_lines,
        "old_dev2_num": old_dev2_num,
        "new_dev2_num": new_dev2_num,
        "added_lines": added_lines,
        "dev1_sha256": dev1_hash_after,
        "physical_flash_verified": False,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stock-exe", type=Path, default=DEFAULT_OFFICIAL_EXE)
    ap.add_argument("--out-exe", type=Path, default=DEFAULT_OUT_EXE)
    args = ap.parse_args()
    info = build_exe(args.stock_exe, args.out_exe)
    for k, v in info.items():
        print(f"{k}: {v}")


if __name__ == "__main__":
    main()
