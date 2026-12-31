#!/usr/bin/env python3
"""Build the SHNGROOT macOS image and the 1 GiB 4K-sector FAT32 shared ESP."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile


MIB = 1 << 20
GIB = 1 << 30
ESP_SIZE_BYTES = GIB
LOG_RESERVE_BYTES = GIB
SAFETY_MARGIN_BYTES = 4 * MIB


def mkfs_vfat() -> str:
    found = shutil.which("mkfs.vfat")
    if found:
        return found
    prefix = subprocess.check_output(["brew", "--prefix", "dosfstools"], text=True).strip()
    candidate = Path(prefix) / "sbin" / "mkfs.vfat"
    if candidate.is_file():
        return str(candidate)
    raise RuntimeError("mkfs.vfat not found")


def verify_fat32(path: Path) -> None:
    data = path.read_bytes()[:512]
    if len(data) != 512 or data[510:512] != b"\x55\xaa":
        raise RuntimeError("Invalid FAT32 boot signature")
    bps = struct.unpack_from("<H", data, 11)[0]
    spc = data[13]
    nfats = data[16]
    rsvd = struct.unpack_from("<H", data, 14)[0]
    total = struct.unpack_from("<I", data, 32)[0]
    fatsz = struct.unpack_from("<I", data, 36)[0]
    clusters = (total - rsvd - nfats * fatsz) // spc
    if bps != 4096 or spc != 1 or clusters < 65525:
        raise RuntimeError(f"Invalid 4K FAT32 geometry: bps={bps}, spc={spc}, clusters={clusters}")
    print(f"[OK] ESP FAT32: 4 KiB sectors, {clusters} clusters, {path.stat().st_size} bytes")


def build_esp(payload: Path, out_esp: Path) -> None:
    if not payload.is_file():
        raise FileNotFoundError(payload)
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1", TZ="UTC")
    with tempfile.TemporaryDirectory(prefix="huanmeng-esp-") as td:
        root = Path(td)
        subprocess.run(["mcopy", "-i", str(payload), "-s", "-m", "::/EFI", str(root)], env=env, check=True)
        efi = root / "EFI"
        toml = efi / "UniXNU" / "unixnu.toml"
        payloads = efi / "UniXNU" / "Payloads"
        if not toml.is_file():
            raise RuntimeError("payload.img is missing EFI/UniXNU/unixnu.toml")
        toml_text = toml.read_text(encoding="utf-8")
        if 'id = "xnu"' not in toml_text:
            raise RuntimeError("unixnu.toml has no xnu entry")
        for name in (
            "kernel.macho",
            "kernel.macho.adt",
            "kernel.macho.trustcache",
            "kernel.macho.gpuaddon",
            "kernel.macho.vroot",
            "scratch-data.img",
        ):
            file = payloads / name
            if not file.is_file() or file.stat().st_size == 0:
                raise RuntimeError(f"payload.img is missing {file.relative_to(root)}")

        (root / "sharky-boot.cfg").write_text(
            "default=HyperOS\ntimeout=5\nlang=zh\nremember_last=0\nonce=fastboot\n",
            encoding="utf-8",
        )

        out_esp.parent.mkdir(parents=True, exist_ok=True)
        with out_esp.open("wb") as handle:
            handle.truncate(ESP_SIZE_BYTES)
        subprocess.run(
            [mkfs_vfat(), "-F", "32", "-S", "4096", "-s", "1", "-n", "WINESP", str(out_esp)],
            check=True,
        )
        verify_fat32(out_esp)
        subprocess.run(["mcopy", "-i", str(out_esp), "-s", "-Q", "-m", str(efi), "::/"], env=env, check=True)
        subprocess.run(["mcopy", "-i", str(out_esp), "-Q", "-m", str(root / "sharky-boot.cfg"), "::/"], env=env, check=True)
        verify_fat32(out_esp)
        listing = subprocess.check_output(
            ["mdir", "-i", str(out_esp), "::/EFI/UniXNU/Payloads"],
            env=env,
            text=True,
        )
        if "kernel.macho" not in listing.lower():
            raise RuntimeError("kernel.macho missing from ESP listing")
        print("[OK] Shared ESP image contains EFI/UniXNU and sharky-boot.cfg")


def build_root(unixnu: Path, device: Path, macos_part_bytes: int, data_gib: int, out_dir: Path) -> None:
    sys.path.insert(0, str(unixnu / "scripts"))
    from unixnu.cli import parser
    from unixnu.config import Context

    ctx = Context(parser().parse_args(["build", "userdata", "-D", str(device), "--os", "macos-27"]))
    objects: list[str] = []
    for window in ctx.board["userdata"]["windows"]:
        name = window["name"]
        vroot = ctx.tree / "build" / f"verified-root-{name}" / "hashes.bin"
        if not vroot.is_file() or vroot.stat().st_size == 0:
            raise RuntimeError(f"Missing verified root table: {vroot}")
        objects += ["--object", f"{name}.vroot={vroot}"]
    if not objects:
        raise RuntimeError("No userdata windows in board.toml")

    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            sys.executable,
            str(unixnu / "unixnu"),
            "build",
            "userdata",
            "--os",
            "macos-27",
            *objects,
        ],
        cwd=str(unixnu),
        check=True,
    )

    target = ctx.work / "userdata"
    report_path = target / "userdata-root.json"
    image_path = target / "userdata-root.img"
    if not report_path.is_file() or not image_path.is_file():
        raise RuntimeError(f"Root image outputs missing under {target}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    image_bytes = int(report["image_bytes"])
    required = image_bytes + data_gib * GIB + LOG_RESERVE_BYTES + SAFETY_MARGIN_BYTES
    print(f"Root image: {image_bytes / GIB:.3f} GiB; Data: {data_gib} GiB; required: {required / GIB:.3f} GiB")
    print(f"macOS partition: {macos_part_bytes / GIB:.3f} GiB; headroom: {(macos_part_bytes - required) / GIB:.3f} GiB")
    if required >= macos_part_bytes:
        raise RuntimeError("Root image + Data + reserve does not fit in the macOS partition")

    shutil.copy2(report_path, out_dir / "huanmeng-macos-root.json")
    print(f"[OK] Built {image_path}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("esp", "root", "both"), default="both")
    ap.add_argument("--unixnu", type=Path, required=True)
    ap.add_argument("--device", type=Path, required=True)
    ap.add_argument("--work-dir", type=Path, required=True)
    ap.add_argument("--macos-part-bytes", type=int, required=True)
    ap.add_argument("--data-gib", type=int, required=True)
    ap.add_argument("--out-esp", type=Path, required=True)
    args = ap.parse_args()

    out_dir = args.out_esp.parent
    if args.mode in ("esp", "both"):
        build_esp(args.work_dir / "payload" / "payload.img", args.out_esp)
    if args.mode in ("root", "both"):
        build_root(args.unixnu, args.device, args.macos_part_bytes, args.data_gib, out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
