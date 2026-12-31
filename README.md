# Huanmeng macOS 16GB triple-boot builder

Private GitHub Actions builder for the Xiaomi Pad 6S Pro 12.4 (`sheng`,
Snapdragon 8 Gen 2, 16GB RAM, 1TB UFS).

The workflow builds the **UniXNU Huanmeng 2026-12-23** macOS 27.3 stack on a
GitHub-hosted `macos-26` runner and publishes a private draft release.

## Planned partition tail

| GPT slot | Name | Size | Owner |
| ---: | --- | ---: | --- |
| 29 | `userdata` | 400.42 GiB | Xiaomi HyperOS |
| 30 | `winesp` | 1 GiB | shared EFI system partition |
| 31 | `win11` | 285 GiB | Windows 11 ARM64 |
| 32 | `macos` | 285 GiB (~285.00 GiB) | Huanmeng macOS 27.3 |

macOS persistent Data is sized at 248 GiB. The remaining space inside the
285 GiB `macos` partition holds the verified read-only macOS root image, the
log reserve and update headroom.

Exact 4 KiB LBAs:

- `macos`: `183034624..257745914`
- partition bytes: `306017447936`

## Required repository secrets

- `UNIXNU_UNIQUE_CHIP_ID`: exactly 8 hexadecimal digits. Use a private device
  seed; do not commit it.
- `UNIXNU_LAB_PASSWORD`: the macOS administrator password for initial user
  `unixnu`.

The workflow validates both secrets without printing them.

## Outputs

The draft release contains:

- `huanmeng-macos-root.img.zst.part-*`: split compressed SHNGROOT image
- `winesp-base.img.zst`: 1 GiB 4K-sector FAT32 shared ESP
- `payload.img`, `kernel.macho`, `boot-16gb.img`, `data.dbr`
- `package.manifest.json`, `BUILD-INFO.txt`, `SHA256SUMS`

Concatenate the root parts in filename order before `zstd -d`.

## Provenance

- Huanmeng workspace/source pins: `zus12873/unixnu-huanmeng` and the
  2026-12-23 repository list recorded by the 16GB+1TB adaptation notes.
- Device packaging and host tests: `UniXNU/UniXNU` and
  `UniXNU/UniXNU-sheng`.
- Build workflow structure influenced by the BSD-2-Clause-Patent packaging
  workflows published by `UniXNU/UniXNU-sheng`.

This repository contains build scripts only. Apple system files are generated
on the runner from Apple's restore image and placed only in the repository's
private draft release. Keep the repository and release private.
