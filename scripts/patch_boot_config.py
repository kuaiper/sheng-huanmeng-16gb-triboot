#!/usr/bin/env python3
"""Patch the embedded UniXNU payload in an existing boot image without rebuilding it.

Only EFI/UniXNU/unixnu.toml is changed.  The FAT image keeps its exact size and
allocation, and unchanged UNXNFAT1 chunks are copied byte-for-byte from the
original boot image.  The output image is self-checked before it is kept.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib


BOOT_SHA256 = "e1587d988a264ea54f66ddaadbfd7b73cfd449aee2c4af1775e09d24e3d901ad"
PAYLOAD_SHA256 = "2aec2df4da025a6a839b6459ce2dc6baf144239ce4e6f9b76480e1acb341c2aa"
PAGE = 4096
FDT_MAGIC = b"\xd0\x0d\xfe\xed"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Fat32:
    """Small read/find helper for the known-good 256 MiB payload FAT32 image."""

    def __init__(self, data: bytes | bytearray):
        self.data = data
        if data[510:512] != b"\x55\xaa":
            raise ValueError("payload is not a FAT boot sector")
        self.bps = struct.unpack_from("<H", data, 11)[0]
        self.spc = data[13]
        self.reserved = struct.unpack_from("<H", data, 14)[0]
        self.nfats = data[16]
        self.spf = struct.unpack_from("<I", data, 36)[0]
        self.rootclus = struct.unpack_from("<I", data, 44)[0]
        self.cluster_size = self.bps * self.spc
        self.fat_off = self.reserved * self.bps
        self.data_off = (self.reserved + self.nfats * self.spf) * self.bps
        if not (512 <= self.bps <= 4096 and self.cluster_size >= 512):
            raise ValueError("unsupported FAT32 geometry")

    def fat_entry(self, cluster: int) -> int:
        return struct.unpack_from("<I", self.data, self.fat_off + cluster * 4)[0] & 0x0FFFFFFF

    def chain(self, first: int) -> list[int]:
        result: list[int] = []
        seen: set[int] = set()
        cluster = first
        while 2 <= cluster < 0x0FFFFFF8:
            if cluster in seen:
                raise ValueError("cyclic FAT chain")
            seen.add(cluster)
            result.append(cluster)
            cluster = self.fat_entry(cluster)
        return result

    def cluster_offset(self, cluster: int) -> int:
        return self.data_off + (cluster - 2) * self.cluster_size

    def read(self, first: int, size: int) -> bytes:
        out = b"".join(
            bytes(self.data[self.cluster_offset(c) : self.cluster_offset(c) + self.cluster_size])
            for c in self.chain(first)
        )
        if len(out) < size:
            raise ValueError("FAT chain is shorter than the directory size")
        return out[:size]

    def entries(self, directory_cluster: int):
        offset = self.cluster_offset(directory_cluster)
        end = offset + len(self.chain(directory_cluster)) * self.cluster_size
        long_name: dict[int, str] = {}
        while offset + 32 <= end:
            entry = bytes(self.data[offset : offset + 32])
            entry_offset = offset
            offset += 32
            if entry[0] == 0:
                break
            if entry[0] == 0xE5:
                long_name.clear()
                continue
            if entry[11] & 0x0F == 0x0F:
                raw = entry[1:11] + entry[14:26] + entry[28:32]
                long_name[entry[0] & 0x1F] = raw.decode("utf-16-le", "replace")
                continue
            short = (
                entry[:8].decode("ascii", "replace").rstrip()
                + "."
                + entry[8:11].decode("ascii", "replace").rstrip()
            ).rstrip(".")
            first_cluster = (struct.unpack_from("<H", entry, 20)[0] << 16) | struct.unpack_from(
                "<H", entry, 26
            )[0]
            full_name = (
                "".join(long_name[k] for k in sorted(long_name)).split("\0", 1)[0]
                if long_name
                else None
            )
            long_name.clear()
            yield (
                entry_offset,
                short,
                full_name,
                entry[11],
                first_cluster,
                struct.unpack_from("<I", entry, 28)[0],
            )

    def find(self, parts: list[str]):
        cluster = self.rootclus
        hit = None
        for part in parts:
            hit = None
            for entry in self.entries(cluster):
                names = [entry[1].lower()]
                if entry[2]:
                    names.append(entry[2].lower())
                if part.lower() in names:
                    hit = entry
                    break
            if hit is None:
                raise ValueError("FAT path not found: " + "/".join(parts))
            cluster = hit[4]
        return hit


def load_ramdisk_module(path: Path):
    spec = importlib.util.spec_from_file_location("unixnu_ramdisk", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def find_payload(d: bytes, logical_size: int) -> tuple[int, int, list[tuple[int, int]]]:
    needle = b"UNXNFAT1"
    cursor = 0
    while True:
        offset = d.find(needle, cursor)
        if offset < 0:
            break
        cursor = offset + 1
        if offset + 24 > len(d):
            continue
        magic, logical, chunk, count = struct.unpack_from("<8sQII", d, offset)
        if (
            magic != needle
            or logical != logical_size
            or chunk != 1024 * 1024
            or count != (logical_size + chunk - 1) // chunk
            or offset + 24 + 8 * count > len(d)
        ):
            continue
        table = [
            struct.unpack_from("<II", d, offset + 24 + 8 * i)
            for i in range(count)
        ]
        if any(a < 24 + 8 * count or length < 8 for a, length in table):
            continue
        end = max(a + length for a, length in table)
        if offset + end > len(d):
            continue
        end8 = (end + 7) & ~7
        if offset + end8 > len(d):
            continue
        return offset, end8, table
    raise ValueError("valid embedded UNXNFAT1 payload not found")


def patch_toml(old: bytes, mode: str) -> bytes:
    text = old.decode("utf-8")
    if text.count('args = "') != 2:
        raise ValueError("expected exactly two xnu argument lines")
    if text.count("aks-keybag=1") != 2:
        raise ValueError("expected exactly two aks-keybag=1 arguments")

    if mode == "diag":
        if text.count("timeout = 1\n") != 1:
            raise ValueError("unexpected boot timeout")
        text = text.replace("timeout = 1\n", "timeout = 15\n", 1)
        old_confirm = "Erase macOS Data and initialize it from this installation seed?"
        new_confirm = "Erase macOS Data and initialize from this seed?"
        if text.count(old_confirm) != 1:
            raise ValueError("unexpected confirm text")
        text = text.replace(old_confirm, new_confirm, 1)
        # Four nonessential boot args are replaced by an equal-length diagnostic set.
        removed = 0
        for token in ("ci-mps=0", "fingerprint=1", "awdl=1", "audio=4"):
            old_token = " " + token
            removed += text.count(old_token)
            text = text.replace(old_token, "")
        if removed != 8:
            raise ValueError(f"expected eight removable diagnostic tokens, found {removed}")
        old_prefix = 'args = "gpu-acd=1 '
        new_prefix = 'args = "-v serial=3 vc-text=1 boot-progress=2 gpu-acd=1 '
        if text.count(old_prefix) != 2:
            raise ValueError("unexpected kernel argument prefix")
        text = text.replace(old_prefix, new_prefix)
    elif mode == "dpu1":
        if text.count("timeout = 1\n") != 1:
            raise ValueError("unexpected boot timeout")
        text = text.replace("timeout = 1\n", "timeout = 9\n", 1)
        add = " dpu-layers=1"
        marker = " gpu-addon=1"
        if text.count(marker) != 2:
            raise ValueError("unexpected gpu-addon marker")
        text = text.replace(marker, add + marker)
        old_confirm = "Erase macOS Data and initialize it from this installation seed?"
        new_confirm = "Initialize macOS Data?"
        if text.count(old_confirm) != 1:
            raise ValueError("unexpected confirm text")
        text = text.replace(old_confirm, new_confirm, 1)
    else:
        raise ValueError(mode)

    encoded = text.encode("utf-8")
    if len(encoded) > len(old):
        raise ValueError(f"patched TOML grew from {len(old)} to {len(encoded)} bytes")
    # Keep the exact file size so FAT allocation and directory entries need no edit.
    return encoded + b" " * (len(old) - len(encoded))


def patch_fat_file(payload: bytes, contents: bytes) -> bytes:
    fat = Fat32(payload)
    entry = fat.find(["EFI", "UniXNU", "unixnu.toml"])
    entry_offset, first_cluster, old_size = entry[0], entry[4], entry[5]
    if len(contents) != old_size:
        raise ValueError("the TOML patch must preserve the FAT file size")
    chain = fat.chain(first_cluster)
    capacity = len(chain) * fat.cluster_size
    if len(contents) > capacity:
        raise ValueError("patched TOML does not fit its existing FAT clusters")

    patched = bytearray(payload)
    position = 0
    for cluster in chain:
        offset = fat.cluster_offset(cluster)
        take = min(fat.cluster_size, max(0, len(contents) - position))
        patched[offset : offset + take] = contents[position : position + take]
        position += take
    if position < len(contents):
        raise ValueError("could not write the complete TOML file")

    verify = Fat32(patched)
    check = verify.find(["EFI", "UniXNU", "unixnu.toml"])
    if verify.read(check[4], check[5]) != contents:
        raise ValueError("FAT readback did not match the patched TOML")
    return bytes(patched)


def repack_payload(
    ramdisk,
    original_packed: bytes,
    original_fat: bytes,
    patched_fat: bytes,
    compressor: Path,
    work: Path,
) -> bytes:
    magic, fat_size, chunk, count = ramdisk.HEADER.unpack_from(original_packed, 0)
    if (
        magic != ramdisk.MAGIC
        or fat_size != len(original_fat)
        or chunk != ramdisk.CHUNK
        or count != (fat_size + chunk - 1) // chunk
    ):
        raise ValueError("embedded payload geometry is invalid")
    if len(patched_fat) != len(original_fat):
        raise ValueError("patched FAT size changed")

    old_table = [
        ramdisk.ENTRY.unpack_from(original_packed, ramdisk.HEADER.size + 8 * i)
        for i in range(count)
    ]
    result = bytearray(ramdisk.HEADER.pack(ramdisk.MAGIC, fat_size, chunk, count))
    result += bytes(ramdisk.ENTRY.size * count)
    new_table: list[tuple[int, int]] = []
    compressed_chunks = 0

    for index, (old_offset, old_length) in enumerate(old_table):
        start = index * chunk
        end = min(start + chunk, fat_size)
        old_chunk = original_fat[start:end]
        new_chunk = patched_fat[start:end]
        if old_chunk == new_chunk:
            compressed = original_packed[old_offset : old_offset + old_length]
        else:
            source = work / f"chunk-{index}.bin"
            output = work / f"chunk-{index}.efi"
            source.write_bytes(new_chunk)
            subprocess.run(
                [str(compressor), "-e", "--uefi", "-q", "-o", str(output), str(source)],
                check=True,
                capture_output=True,
            )
            compressed = output.read_bytes()
            output.unlink()
            source.unlink()
            compressed_chunks += 1
        new_table.append((len(result), len(compressed)))
        result += compressed
        result += bytes(-len(result) % 8)

    for index, entry in enumerate(new_table):
        ramdisk.ENTRY.pack_into(result, ramdisk.HEADER.size + 8 * index, *entry)

    decoded = work / "decoded-fat.img"
    packed = work / "repacked-payload.unxfat1"
    packed.write_bytes(result)
    os.environ["PATH"] = str(compressor.parent) + os.pathsep + os.environ.get("PATH", "")
    ramdisk.decode(packed, decoded)
    if decoded.read_bytes() != patched_fat:
        raise ValueError("repacked payload did not decode to the patched FAT")
    decoded.unlink()
    packed.unlink()
    return bytes(result)


def rebuild_boot(
    boot: bytes,
    prefix: bytes,
    new_packed: bytes,
    fdt: bytes,
    signature: bytes,
) -> bytes:
    combined = bytearray(prefix + new_packed)
    combined += bytes(-len(combined) % PAGE)
    if len(combined) < 60 or combined[56:60] != b"ARM\x64":
        raise ValueError("BootShim ARM64 Image header is missing")
    struct.pack_into("<Q", combined, 0x10, len(combined))

    compressed_kernel = gzip.compress(bytes(combined), compresslevel=9, mtime=0) + fdt
    header = bytearray(boot[:PAGE])
    header[:8] = b"ANDROID!"
    struct.pack_into("<I", header, 8, len(compressed_kernel))
    if struct.unpack_from("<I", header, 0x28)[0] != 4:
        raise ValueError("source boot image is not Android boot header v4")
    if struct.unpack_from("<I", header, 12)[0] != 0:
        raise ValueError("source boot image unexpectedly has an Android ramdisk")
    kernel_pages = (len(compressed_kernel) + PAGE - 1) // PAGE
    output = (
        bytes(header)
        + compressed_kernel
        + bytes(kernel_pages * PAGE - len(compressed_kernel))
        + signature
    )
    return output


def parse_source(boot: bytes, payload: bytes, ramdisk):
    if boot[:8] != b"ANDROID!":
        raise ValueError("source is not an Android boot image")
    kernel_size, ramdisk_size, _, header_size = struct.unpack_from("<4I", boot, 8)
    header_version = struct.unpack_from("<I", boot, 0x28)[0]
    signature_size = struct.unpack_from("<I", boot, 1580)[0]
    if header_version != 4 or header_size != 1584 or ramdisk_size != 0:
        raise ValueError("source boot image has unexpected v4 geometry")
    kernel_region = boot[PAGE : PAGE + kernel_size]
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    combined = decompressor.decompress(kernel_region) + decompressor.flush()
    fdt = decompressor.unused_data
    if not decompressor.eof or not fdt.startswith(FDT_MAGIC):
        raise ValueError("source gzip+FDT stream did not parse")
    if struct.unpack_from("<Q", combined, 0x10)[0] != len(combined):
        raise ValueError("source ARM64 image_size does not match its decoded size")
    payload_offset, packed_length, table = find_payload(combined, len(payload))
    packed = combined[payload_offset : payload_offset + packed_length]
    signature_start = PAGE + ((kernel_size + PAGE - 1) // PAGE) * PAGE
    signature = boot[signature_start : signature_start + signature_size]
    if len(signature) != signature_size or any(signature):
        raise ValueError("unexpected source signature block")
    if len(boot) != signature_start + signature_size:
        raise ValueError("unexpected trailing bytes in source boot image")
    return combined[:payload_offset], packed, fdt, signature, table


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--boot", required=True, type=Path)
    parser.add_argument("--payload", required=True, type=Path)
    parser.add_argument("--ramdisk-py", required=True, type=Path)
    parser.add_argument("--compressor", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--mode", choices=("diag", "diag-aks0", "dpu1", "dpu1-aks0"))
    parser.add_argument("--name", required=True)
    args = parser.parse_args()

    boot = args.boot.read_bytes()
    payload = args.payload.read_bytes()
    if sha256(boot) != BOOT_SHA256:
        raise SystemExit(f"unexpected boot SHA256: {sha256(boot)}")
    if sha256(payload) != PAYLOAD_SHA256:
        raise SystemExit(f"unexpected payload SHA256: {sha256(payload)}")
    if not args.compressor.is_file():
        raise SystemExit(f"TianoCompress not found: {args.compressor}")

    ramdisk = load_ramdisk_module(args.ramdisk_py)
    prefix, packed, fdt, signature, _ = parse_source(boot, payload, ramdisk)
    fat = Fat32(payload)
    entry = fat.find(["EFI", "UniXNU", "unixnu.toml"])
    old_toml = fat.read(entry[4], entry[5])

    base_mode = args.mode.removeprefix("diag").removeprefix("-aks0")
    if args.mode.startswith("diag"):
        base_mode = "diag"
    elif args.mode.startswith("dpu1"):
        base_mode = "dpu1"
    new_toml = patch_toml(old_toml, base_mode)
    if args.mode.endswith("-aks0"):
        if new_toml.count(b"aks-keybag=1") != 2:
            raise SystemExit("expected two aks-keybag=1 entries before override")
        new_toml = new_toml.replace(b"aks-keybag=1", b"aks-keybag=0")
        if len(new_toml) != len(old_toml):
            raise SystemExit("aks-keybag override changed the file size")

    patched_payload = patch_fat_file(payload, new_toml)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="boot-patch-", dir=args.out_dir) as td:
        work = Path(td)
        new_packed = repack_payload(
            ramdisk,
            packed,
            payload,
            patched_payload,
            args.compressor,
            work,
        )
        output = rebuild_boot(boot, prefix, new_packed, fdt, signature)

        output_path = args.out_dir / args.name
        output_path.write_bytes(output)

        # Full independent readback and structural verification.
        written = output_path.read_bytes()
        prefix2, packed2, fdt2, signature2, _ = parse_source(written, payload, ramdisk)
        # Only the ARM64 Image image_size field at +0x10 may differ in the prefix.
        if prefix2[:0x10] != prefix[:0x10] or prefix2[0x18:] != prefix[0x18:]:
            raise SystemExit("BootShim/UEFI prefix changed outside ARM64 image_size")
        if fdt2 != fdt or signature2 != signature:
            raise SystemExit("boot image FDT or signature changed")
        decoded = work / "final-fat.img"
        unpacked = work / "final-payload.unxfat1"
        unpacked.write_bytes(packed2)
        os.environ["PATH"] = str(args.compressor.parent) + os.pathsep + os.environ.get("PATH", "")
        ramdisk.decode(unpacked, decoded)
        final_fat = decoded.read_bytes()
        final_file = Fat32(final_fat).find(["EFI", "UniXNU", "unixnu.toml"])
        final_toml = Fat32(final_fat).read(final_file[4], final_file[5])
        if final_toml != new_toml:
            raise SystemExit("final boot image TOML readback mismatch")
        if final_fat != patched_payload:
            raise SystemExit("final boot image FAT readback mismatch")

    report = {
        "output": output_path.name,
        "output_bytes": len(output),
        "output_sha256": sha256(output),
        "source_boot_sha256": BOOT_SHA256,
        "source_payload_sha256": PAYLOAD_SHA256,
        "mode": args.mode,
        "toml_old_bytes": len(old_toml),
        "toml_new_bytes": len(new_toml),
        "toml_sha256": sha256(new_toml),
        "prefix_bytes": len(prefix),
        "payload_packed_bytes": len(new_packed),
        "fdt_bytes": len(fdt),
        "signature_bytes": len(signature),
        "readback_verified": True,
    }
    (args.out_dir / (args.name + ".json")).write_text(json.dumps(report, indent=2) + "\n")
    print(new_toml.decode("utf-8").rstrip())
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
