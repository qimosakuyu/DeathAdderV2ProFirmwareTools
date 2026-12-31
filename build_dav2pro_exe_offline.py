"""Offline builder & verifier for DeathAdder V2 Pro (007D/007C, v2.05.01_r1, PAW3399):
  - Unlock EXE:  DeathAdderV2Pro_007D007C_Unlock_v2.99.00.exe
  - Rollback EXE: DeathAdderV2Pro_007D007C_Rollback_v2.05.01.exe
Does NOT run any updater, does NOT touch hardware, refuses to overwrite official input.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
import io
import os
from pathlib import Path
from output_guard import ensure_new_output, create_owned_temp, cleanup_owned_temp, publish_verified_outputs
import struct
import sys
import zipfile

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from sfx_utils import (
    ZIP_LEN_OFFSET,
    ZIP_START_OFFSET,
    calc_pe_checksum,
    decode_ihex,
    parse_dotnet_resources,
    resolve_out_dir,
    resolve_stock_exe,
)
from test_dav2pro_dispatch import (
    BASE,
    SIZE,
    build_patched_image,
)

UPGRADE_GATE_VER = "2.99.00"
ROLLBACK_GATE_VER = "9.99.99"
STOCK_VER = "2.05.01"
OFFICIAL_FILENAME = "DeathAdderV2Pro_007D007C_FirmwareUpdater_v2.05.01_r1.exe"
EXPECTED_OFFICIAL_EXE_SHA256 = "945ea29e37e2b5a14550d12766b84dce73490427bb48800d1ba696d9d8182ab5"
INTERNAL_VER_VA = 0x00053F90       # internal FW version bytes read by 00:81 & 00:87
INTERNAL_VER_STOCK = bytes([2, 5, 1])
INTERNAL_VER_PATCHED = bytes([2, 99, 0])  # v2.99.00 matches UPGRADE_GATE_VER
TXPOWER_PATCH_VA = 0x00035814      # movs r0, #4 (04 20) -> #8 (08 20) for +8 dBm RADIO->TXPOWER


def format_ihex_record(addr: int, kind: int, payload: bytes) -> str:
    rec = bytes([len(payload), (addr >> 8) & 0xFF, addr & 0xFF, kind]) + payload
    csum = (-sum(rec)) & 0xFF
    return ":" + (rec + bytes([csum])).hex().upper()


def patch_dotnet_resources_in_place(res_bytes: bytes, base_va: int, dev2_new: bytes | None, new_gate_ver: str) -> tuple[bytes, int]:
    entries = parse_dotnet_resources(res_bytes)
    dev2_ver = entries["DevFWVer2"]
    assert dev2_ver["val"] == STOCK_VER and len(new_gate_ver) == dev2_ver["str_len"], "gate ver mismatch"

    res_mut = bytearray(res_bytes)
    so = dev2_ver["str_offset"]
    res_mut[so : so + len(new_gate_ver)] = new_gate_ver.encode("utf-8")

    patched_lines = 0
    if dev2_new is not None:
        old_items = sorted(
            (int(k[len("Dev2FWLine") :]), entries[k])
            for k in entries
            if k.startswith("Dev2FWLine") and k[len("Dev2FWLine") :].isdigit()
        )
        cur_base = 0
        for _, ent in old_items:
            line = ent["val"]
            rec = bytes.fromhex(line.strip()[1:])
            n, addr, kind, payload = rec[0], int.from_bytes(rec[1:3], "big"), rec[3], rec[4:-1]
            if kind == 2:
                cur_base = int.from_bytes(payload, "big") << 4
                continue
            if kind == 4:
                cur_base = int.from_bytes(payload, "big") << 16
                continue
            if kind != 0:
                continue
            va = cur_base + addr
            if base_va <= va < base_va + len(dev2_new):
                new_payload = dev2_new[va - base_va : va - base_va + n]
                if new_payload != payload:
                    new_line = format_ihex_record(addr, 0, new_payload) + line[len(line.rstrip()):]
                    assert len(new_line) == ent["str_len"], "HEX line len mismatch"
                    res_mut[ent["str_offset"] : ent["str_offset"] + ent["str_len"]] = new_line.encode("ascii")
                    patched_lines += 1
        assert patched_lines > 0, "no Dev2FWLine patched"
    return bytes(res_mut), patched_lines


def build_sfx(official_exe: Path, output_exe: Path, dev2_target: bytes | None, gate_ver: str, raw: bytes | None = None) -> dict:
    ensure_new_output(output_exe)
    if not official_exe.is_file():
        raise FileNotFoundError(f"Missing {official_exe}")
    if official_exe.resolve() == output_exe.resolve():
        raise ValueError("Refusing to overwrite official EXE")

    if raw is None:
        raw = official_exe.read_bytes()
    if raw[ZIP_START_OFFSET : ZIP_START_OFFSET + 4] != b"PK\x03\x04":
        raise RuntimeError("SFX ZIP start signature mismatch")
    orig_zip_len, = struct.unpack_from("<Q", raw, ZIP_LEN_OFFSET)
    with zipfile.ZipFile(io.BytesIO(raw[ZIP_START_OFFSET : ZIP_START_OFFSET + orig_zip_len]), "r") as old_zip:
        res_bytes = old_zip.read("DeviceUpdater.resources")
        entries = parse_dotnet_resources(res_bytes)

        off_dev1 = decode_ihex(entries, "Dev1FWLine")
        off_dev2 = decode_ihex(entries, "Dev2FWLine")
        assert len(off_dev2) == SIZE

        expected_dev2 = off_dev2 if dev2_target is None else dev2_target
        new_res, patched_lines = patch_dotnet_resources_in_place(res_bytes, BASE, dev2_target, gate_ver)

        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as nz:
            for info in old_zip.infolist():
                data = new_res if info.filename == "DeviceUpdater.resources" else old_zip.read(info.filename)
                zi = zipfile.ZipInfo(filename=info.filename, date_time=info.date_time)
                zi.compress_type = info.compress_type
                zi.external_attr = info.external_attr
                nz.writestr(zi, data, compress_type=info.compress_type)
    zip_bytes = zbuf.getvalue()

    sfx_mut = bytearray(raw[:ZIP_START_OFFSET])
    struct.pack_into("<Q", sfx_mut, ZIP_LEN_OFFSET, len(zip_bytes))
    pe_off, = struct.unpack_from("<I", sfx_mut, 0x3C)
    opt_magic, = struct.unpack_from("<H", sfx_mut, pe_off + 24)
    assert opt_magic in (0x10B, 0x20B)
    dd_off = pe_off + 24 + (96 if opt_magic == 0x10B else 112)
    struct.pack_into("<II", sfx_mut, dd_off + 4 * 8, 0, 0)

    final_exe = bytearray(sfx_mut) + zip_bytes
    csum_off = pe_off + 24 + 64
    struct.pack_into("<I", final_exe, csum_off, calc_pe_checksum(final_exe))

    tmp_out, tmp_stream, tmp_identity = create_owned_temp(output_exe)
    try:
        with tmp_stream as f:
            f.write(final_exe)
            f.flush()
            os.fsync(f.fileno())
        rb = tmp_out.read_bytes()
        assert calc_pe_checksum(rb) == struct.unpack_from("<I", rb, csum_off)[0], "PE CheckSum mismatch"
        assert struct.unpack_from("<II", rb, dd_off + 32) == (0, 0), "Cert table not zeroed"
        rb_zip_len, = struct.unpack_from("<Q", rb, ZIP_LEN_OFFSET)
        assert rb_zip_len == len(zip_bytes), "ZIP len mismatch"
        with zipfile.ZipFile(io.BytesIO(rb[ZIP_START_OFFSET : ZIP_START_OFFSET + rb_zip_len]), "r") as rb_zip:
            assert rb_zip.testzip() is None, "ZIP CRC failed"
            rb_entries = parse_dotnet_resources(rb_zip.read("DeviceUpdater.resources"))
        assert rb_entries["DevFWVer2"]["val"] == gate_ver, "DevFWVer2 mismatch"
        assert rb_entries["DevFWVer1"]["val"] == STOCK_VER, "DevFWVer1 altered"
        assert decode_ihex(rb_entries, "Dev1FWLine") == off_dev1, "Dev1 altered"
        rb_dev2 = decode_ihex(rb_entries, "Dev2FWLine")
        assert rb_dev2 == expected_dev2, "Dev2 mismatch"
        diffs = sum(1 for a, b in zip(off_dev2, rb_dev2) if a != b)
        os.link(tmp_out, output_exe)
        return {
            "path": str(output_exe),
            "size": len(rb),
            "sha256": hashlib.sha256(rb).hexdigest(),
            "gate_ver": gate_ver,
            "patched_lines": patched_lines,
            "dev2_diff_bytes": diffs,
            "dev2_sha256": hashlib.sha256(rb_dev2).hexdigest(),
        }
    finally:
        cleanup_owned_temp(tmp_out, tmp_identity)



def publish_output_pair(staged_paths: list[Path], final_paths: list[Path], marker_path: Path) -> None:
    records = []
    expected = {}
    for path in staged_paths:
        raw = path.read_bytes()
        record = {"name": path.name, "size_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        records.append(record)
        expected[path.name] = (len(raw), record["sha256"])
    marker_bytes = (json.dumps({"status": "VERIFIED_COMPLETE", "artifacts": records},
                               ensure_ascii=False, indent=2)).encode("utf-8")

    def verify(path: Path) -> None:
        raw = path.read_bytes()
        size, digest = expected[path.name]
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != digest:
            raise RuntimeError("Output-set readback mismatch: " + str(path))

    publish_verified_outputs(staged_paths, final_paths, marker_path, marker_bytes, verify)

def main() -> None:
    ap = argparse.ArgumentParser(description="Offline builder for DeathAdder V2 Pro Unlock & Rollback EXEs")
    ap.add_argument("--official", default=None, help="Path to stock DeathAdder V2 Pro updater EXE")
    ap.add_argument("--out-dir", default=None, help="Output directory (default: ./out or RAZER_OUT_DIR)")
    ap.add_argument("--txpower8", action="store_true", help="Unlock nRF52840 RADIO->TXPOWER from +4 dBm to +8 dBm")
    args = ap.parse_args()
    official_exe = resolve_stock_exe("DAV2PRO_STOCK", OFFICIAL_FILENAME, args.official)
    out_dir = resolve_out_dir(HERE, args.out_dir)

    raw = official_exe.read_bytes()
    actual_sha = hashlib.sha256(raw).hexdigest().lower()
    if not (actual_sha == EXPECTED_OFFICIAL_EXE_SHA256):
        raise RuntimeError(f"Official EXE SHA-256 mismatch: {actual_sha}")
    if raw[ZIP_START_OFFSET : ZIP_START_OFFSET + 4] != b"PK\x03\x04":
        raise RuntimeError("SFX ZIP start signature mismatch")
    orig_zip_len, = struct.unpack_from("<Q", raw, ZIP_LEN_OFFSET)
    with zipfile.ZipFile(io.BytesIO(raw[ZIP_START_OFFSET : ZIP_START_OFFSET + orig_zip_len]), "r") as old_zip:
        entries = parse_dotnet_resources(old_zip.read("DeviceUpdater.resources"))
    stock_dev2 = decode_ihex(entries, "Dev2FWLine")
    patched_dev2, _, _, _ = build_patched_image(stock_dev2)
    mut = bytearray(patched_dev2)
    assert mut[INTERNAL_VER_VA - BASE : INTERNAL_VER_VA - BASE + 3] == INTERNAL_VER_STOCK
    mut[INTERNAL_VER_VA - BASE : INTERNAL_VER_VA - BASE + 3] = INTERNAL_VER_PATCHED
    if args.txpower8:
        assert mut[TXPOWER_PATCH_VA - BASE : TXPOWER_PATCH_VA - BASE + 2] == b"\x04\x20"
        mut[TXPOWER_PATCH_VA - BASE : TXPOWER_PATCH_VA - BASE + 2] = b"\x08\x20"
    patched_dev2 = bytes(mut)

    tag = "_MaxRF8dBm" if args.txpower8 else ""
    unlock_out = out_dir / f"DeathAdderV2Pro_007D007C_Unlock{tag}_v{UPGRADE_GATE_VER}.exe"
    rollback_out = out_dir / f"DeathAdderV2Pro_007D007C_Rollback_v{STOCK_VER}.exe"

    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".r3-dav2pro-", dir=out_dir) as stage_dir:
        stage = Path(stage_dir)
        staged_unlock, staged_rollback = stage / unlock_out.name, stage / rollback_out.name
        r_unlock = build_sfx(official_exe, staged_unlock, patched_dev2, UPGRADE_GATE_VER, raw=raw)
        r_roll = build_sfx(official_exe, staged_rollback, None, ROLLBACK_GATE_VER, raw=raw)
        publish_output_pair([staged_unlock, staged_rollback], [unlock_out, rollback_out],
                             out_dir / f"{unlock_out.stem}-build-complete.json")
    r_unlock["path"] = str(unlock_out)
    r_roll["path"] = str(rollback_out)
    print("UNLOCK  :", r_unlock)
    print("ROLLBACK:", r_roll)
    print("DAV2PRO_EXES_VERIFIED_OK")


if __name__ == "__main__":
    main()
