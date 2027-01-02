"""Offline Unicorn Cortex-M4 & EXE verification tests for DeathAdder V2 Pro (007D/007C)
Tail-Flash XIP Wired SOF Adaptive Late-Read Engine.

Strictly offline: never runs any vendor updater and never touches hardware.
"""
from __future__ import annotations

import io
import struct
import sys
import zipfile
from pathlib import Path
from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP

HERE = Path(__file__).resolve().parent
GH_VFT = HERE.parent / "gh-vft"
for p in (str(HERE), str(GH_VFT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_dav2pro_tail_wired as bw
from sfx_utils import ZIP_START_OFFSET, decode_ihex, parse_dotnet_resources

# Hardware & RAM addresses matching wired_lateread_dav2pro.c
RAM_MODE = 0x2000305C
RAM_TICK = 0x20003148
RAM_TRIG = 0x20003026
RAM_DIV = 0x20003BBE
STATE_RAM = 0x20020000

TIMER3_BASE = 0x4001A000
PPI_BASE = 0x4001F000
USBD_EVENTS_ENDEPIN1 = 0x40027160  # R2: EVENTS_EPDATA
USBD_EVENTS_SOF = 0x40027154

SENTINEL_RET = 0x00026000  # unused return trap


def _read_state(mu: Uc) -> dict:
    fields = struct.unpack("<12I", mu.mem_read(STATE_RAM, 48))
    names = [
        "magic", "armed", "target_delay_us", "last_epin1_us", "last_now_us",
        "last_burst_us", "burst_pending_ack",
        "deferred_cnt", "lateread_cnt", "failsafe_cnt", "bypass_cnt", "disarm_cnt",
    ]
    return dict(zip(names, fields))


def _make_emu(dev2_patched: bytes, tail_blob: bytes):
    mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    # Map Flash (0x00020000..0x00060000), SRAM (0x20000000..0x20040000), Periph (0x40000000..0x40030000)
    mu.mem_map(0x00020000, 0x40000)
    mu.mem_map(0x20000000, 0x40000)
    mu.mem_map(0x40000000, 0x30000)

    mu.mem_write(bw.BASE, dev2_patched)
    mu.mem_write(bw.TAIL_FLASH_BASE, tail_blob)

    # Stub stock motion_poll (0x000425F0) with BX LR (0x4770) so we count exact invocations
    mu.mem_write(bw.STOCK_MOTION_POLL_VA, struct.pack("<H", 0x4770))

    stock_calls = [0]

    def on_code(uc, addr, size, user_data):
        if addr == bw.STOCK_MOTION_POLL_VA:
            stock_calls[0] += 1

    mu.hook_add(UC_HOOK_CODE, on_code, begin=bw.STOCK_MOTION_POLL_VA, end=bw.STOCK_MOTION_POLL_VA + 2)
    return mu, stock_calls


def _run_hook(mu: Uc) -> None:
    mu.reg_write(UC_ARM_REG_SP, 0x2000FD00)
    mu.reg_write(UC_ARM_REG_LR, SENTINEL_RET | 1)
    mu.emu_start(bw.TAIL_FLASH_BASE | 1, SENTINEL_RET, count=5000)


def run_all_tests() -> None:
    assert bw.DEFAULT_OUT_EXE.is_file(), f"Built EXE missing: {bw.DEFAULT_OUT_EXE}"
    raw_out = bw.DEFAULT_OUT_EXE.read_bytes()
    zf = zipfile.ZipFile(io.BytesIO(raw_out[ZIP_START_OFFSET:]), "r")
    res_name = [n for n in zf.namelist() if n.endswith(".resources")][0]
    entries = parse_dotnet_resources(zf.read(res_name))
    assert entries["DevFWVer2"]["val"] == bw.GATE_VER

    full_img = bytes(decode_ihex(entries, "Dev2FWLine"))
    dev2_patched = full_img[: bw.SIZE]
    tail_off = bw.TAIL_FLASH_BASE - bw.BASE
    tail_blob = full_img[tail_off:]
    assert len(tail_blob) >= 64, "Tail blob missing from built EXE IHEX"

    mu, stock_calls = _make_emu(dev2_patched, tail_blob)

    # Test 1: Wired mode (4) arms TIMER3 (1 MHz, 32-bit, no IRQ) & PPI CH11/CH12 (S140-safe)
    mu.mem_write(RAM_MODE, bytes([4]))
    mu.mem_write(RAM_DIV, bytes([1]))
    mu.mem_write(0x40027500, struct.pack('<I', 1))  # USBD_ENABLE=1
    mu.mem_write(0x200023FC, bytes([1]))  # 1000 Hz
    mu.mem_write(RAM_TICK, bytes([1]))
    mu.mem_write(RAM_TRIG, bytes([0]))
    mu.mem_write(TIMER3_BASE + 0x544, struct.pack("<I", 100))  # CC[1] = 100 us (< 700 us)
    _run_hook(mu)
    st = _read_state(mu)
    assert st["magic"] == 0x44325232 and st["armed"] == 1
    assert struct.unpack("<I", mu.mem_read(TIMER3_BASE + 0x510, 4))[0] == 4   # PRESCALER=4 (1 MHz)
    assert struct.unpack("<I", mu.mem_read(TIMER3_BASE + 0x508, 4))[0] == 3   # BITMODE=3 (32-bit)
    assert struct.unpack("<I", mu.mem_read(TIMER3_BASE + 0x308, 4))[0] == 0xFFFFFFFF  # INTENCLR
    assert struct.unpack("<I", mu.mem_read(PPI_BASE + 0x568, 4))[0] == USBD_EVENTS_SOF
    assert struct.unpack("<I", mu.mem_read(PPI_BASE + 0x56C, 4))[0] == TIMER3_BASE + 0x00C
    assert struct.unpack("<I", mu.mem_read(PPI_BASE + 0x93C, 4))[0] == TIMER3_BASE + 0x000
    assert struct.unpack("<I", mu.mem_read(PPI_BASE + 0x570, 4))[0] == USBD_EVENTS_ENDEPIN1
    assert struct.unpack("<I", mu.mem_read(PPI_BASE + 0x574, 4))[0] == TIMER3_BASE + 0x040
    assert struct.unpack("<I", mu.mem_read(PPI_BASE + 0x504, 4))[0] == ((1 << 11) | (1 << 12))
    print("[PASS 1/8] Wired mode=4 arms TIMER3 (1MHz/32-bit/no-IRQ) + PPI CH11/CH12 (S140-safe)")

    # Test 2: Early phase (100 us < 700 us) defers PAW3399 read
    assert st["deferred_cnt"] == 1 and stock_calls[0] == 0
    print("[PASS 2/8] Early phase (100 us < 700 us) defers PAW3399 burst read")

    # Test 3: Late-read window (750 us >= 740 us) executes PAW3399 burst read
    mu.mem_write(TIMER3_BASE + 0x544, struct.pack("<I", 750))
    _run_hook(mu)
    st = _read_state(mu)
    assert st["lateread_cnt"] == 1 and stock_calls[0] == 1
    print("[PASS 3/8] Late-read window (750 us >= 740 us) triggers stock PAW3399 burst")

    # Test 4: Adaptive phase-lock from hardware-captured EPIN1 CC[0] = 960 us -> target moves toward 780 us
    mu.mem_write(0x4002746C, struct.pack("<I", 1 << 1))  # R3-01: exclusive EPIN1
    mu.mem_write(TIMER3_BASE + 0x540, struct.pack("<I", 960))
    mu.mem_write(TIMER3_BASE + 0x544, struct.pack("<I", 750))  # 710 < new target (720) -> deferred!
    _run_hook(mu)
    st = _read_state(mu)
    assert st["target_delay_us"] == 760, f"Expected 760, got {st['target_delay_us']}"
    assert st["deferred_cnt"] == 2 and stock_calls[0] == 1
    print("[PASS 4/8] Adaptive EPIN1 phase-lock (CC[0]=960 us -> target=720 us, 710 us deferred)")

    # Test 5: Anti-stall failsafe (now_us = 950 us >= 920 us) executes immediately
    mu.mem_write(TIMER3_BASE + 0x544, struct.pack("<I", 950))
    _run_hook(mu)
    st = _read_state(mu)
    assert st["failsafe_cnt"] == 1 and stock_calls[0] == 2
    print("[PASS 5/8] Anti-stall failsafe (950 us >= 920 us) executes immediately")

    # Test 6: Forced trigger flag (trig=1) bypasses deferral
    mu.mem_write(RAM_TRIG, bytes([1]))
    mu.mem_write(TIMER3_BASE + 0x544, struct.pack("<I", 50))
    _run_hook(mu)
    st = _read_state(mu)
    assert st["bypass_cnt"] == 1 and stock_calls[0] == 3
    mu.mem_write(RAM_TRIG, bytes([0]))
    print("[PASS 6/8] Forced trig_flag=1 bypasses deferral")

    # Test 7: Mode switch to 2.4G wireless (mode=1) immediately disarms PPI CH11/12 & stops TIMER3
    mu.mem_write(RAM_MODE, bytes([1]))
    mu.mem_write(PPI_BASE + 0x508, struct.pack("<I", 0))
    mu.mem_write(TIMER3_BASE + 0x004, struct.pack("<I", 0))
    _run_hook(mu)
    st = _read_state(mu)
    assert st["armed"] == 0 and st["disarm_cnt"] == 1 and stock_calls[0] == 4
    assert struct.unpack("<I", mu.mem_read(PPI_BASE + 0x508, 4))[0] == ((1 << 11) | (1 << 12))
    assert struct.unpack("<I", mu.mem_read(TIMER3_BASE + 0x004, 4))[0] == 1
    print("[PASS 7/8] Mode switch 4->1 (2.4G) cleanly disarms PPI CH11/12 & stops TIMER3")

    # Test 8: BLE mode (mode=2) passes straight through without re-arming
    mu.mem_write(RAM_MODE, bytes([2]))
    _run_hook(mu)
    st = _read_state(mu)
    assert st["armed"] == 0 and stock_calls[0] == 5
    print("[PASS 8/8] BLE mode=2 stays disarmed and passes straight through")
    print("ALL 8/8 DAV2 PRO TAIL WIRED TESTS PASSED!")


if __name__ == "__main__":
    run_all_tests()
