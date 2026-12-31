#!/usr/bin/env python3
"""Adapt the pinned UniXNU Huanmeng workspace to the agreed three-OS layout.

Layout:
  userdata (HyperOS) : 3094592..108061439   (~400.4 GiB)
  winesp             : 108061440..108323583 (1 GiB)
  win11              : 108323584..183034623 (285 GiB)
  macos              : 183034624..257745914 (285 GiB)

The macOS kernel reads its SHNGROOT container from the GPT partition named
"macos", and the board geometry must describe that same partition.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
import tomllib


PROFILE = "macos-27.3-26C5035r"
MAXVNODES_16G = 98304


def replace_once(path: Path, old: str, new: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"{label}: expected exactly one match in {path}, found {count}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"[OK] {label}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", type=Path, required=True)
    ap.add_argument("--macos-first-lba", type=int, default=183034624)
    ap.add_argument("--macos-last-lba", type=int, default=257745914)
    ap.add_argument("--data-gib", type=int, default=248)
    args = ap.parse_args()

    workspace = args.workspace.resolve()
    device = workspace / "UniXNU-sheng"
    board = device / "board.toml"
    if not board.is_file():
        raise FileNotFoundError(board)
    if not (0 < args.macos_first_lba < args.macos_last_lba):
        raise ValueError("Invalid macOS LBA range")
    if not (64 <= args.data_gib <= 400):
        raise ValueError("data_gib outside expected range")

    text = board.read_text(encoding="utf-8")
    changes = (
        ('"first_lba" = 3094592', f'"first_lba" = {args.macos_first_lba}', "partition first LBA"),
        ('"last_lba" = 64007162', f'"last_lba" = {args.macos_last_lba}', "partition last LBA"),
        ('"kern.maxvnodes" = 32768', f'"kern.maxvnodes" = {MAXVNODES_16G}', "16 GB maxvnodes"),
        ('"data_gib" = 210', f'"data_gib" = {args.data_gib}', "macOS Data size"),
    )
    for old, new, label in changes:
        if text.count(old) != 1:
            raise RuntimeError(f"{label}: expected one occurrence of {old!r}, found {text.count(old)}")
        text = text.replace(old, new, 1)
    board.write_text(text, encoding="utf-8")

    parsed = tomllib.loads(board.read_text(encoding="utf-8"))
    assert parsed["userdata"]["first_lba"] == args.macos_first_lba
    assert parsed["userdata"]["last_lba"] == args.macos_last_lba
    assert parsed["adt"]["defaults"]["u32"]["kern.maxvnodes"] == MAXVNODES_16G
    mac = parsed["os_overrides"][PROFILE]["payload"]
    assert mac["runtime"]["data_gib"] == args.data_gib
    assert mac["runtime"]["skip_setup"] is True
    assert mac["size_mib"] == 256
    print(
        "[OK] board.toml:",
        f"rootLBA={args.macos_first_lba}..{args.macos_last_lba}",
        f"data_gib={args.data_gib}",
        f"maxvnodes={MAXVNODES_16G}",
    )

    root_layout = device / "drivers" / "ShengUfs" / "RootLayout.h"
    replace_once(
        root_layout,
        'static const char wanted[] = "userdata";',
        'static const char wanted[] = "macos";',
        "ShengUfs RootLayout selects macos partition",
    )

    source_storage = device / "package" / "SourceStorage.cpp"
    replace_once(
        source_storage,
        'native_ufs_part_find("userdata", &lun, &part, &partBlocks)',
        'native_ufs_part_find("macos", &lun, &part, &partBlocks)',
        "SourceStorage selects macos partition",
    )

    # Guard against accidental partial patching when the script is run twice.
    wanted_count = root_layout.read_text(encoding="utf-8").count('static const char wanted[] = "macos";')
    source_count = source_storage.read_text(encoding="utf-8").count('native_ufs_part_find("macos", &lun, &part, &partBlocks)')
    if wanted_count != 1 or source_count != 1:
        raise RuntimeError("Post-patch verification failed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
