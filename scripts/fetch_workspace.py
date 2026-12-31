#!/usr/bin/env python3
"""Restore the pinned UniXNU Huanmeng 2026-12-23 multi-repository workspace.

The pins below are the 41 repositories used by the 16 GB + 1 TB build record.
Each repository is cloned into the exact path expected by the workspace scripts.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import os
from pathlib import Path
import subprocess
import sys
import time


PINS = (
    ("UniXNU", "zus12873", "UniXNU", "cc2d2cff742a9bd0a578c183eef6de05d22b61bb", None),
    ("UniXNU-sheng", "zus12873", "UniXNU-sheng", "d076e96b204955999bf09b521d96bdb5aa320cd2", None),
    ("UniXNU-sm8550-common", "zus12873", "UniXNU-sm8550-common", "1c97c2882f24ddc1272aedeeaae31ce715bce26d", None),
    ("deps/ArmDTPlatform", "zus12873", "ArmDTPlatform", "0ad6457f0da4867e402c65dba9eb990092d35507", None),
    ("deps/QcomDwc3", "zus12873", "QcomDwc3", "cea6ab39ae792ce433e1e947c4e7f5148f903cd3", None),
    ("deps/GopFramebuffer", "zus12873", "GopFramebuffer", "3c25590c4a5540e0cd4d070a345fffaa9b69742c", None),
    ("deps/Ath12kWifi", "zus12873", "Ath12kWifi", "3c88f01029792fe5850d53aa4835265b0e166ff1", None),
    ("deps/QcomIris", "UniXNU", "QcomIris", "d037ff989b174053979275f0cb444811fa397c86", "refs/pull/3/head"),
    ("NativeMetal", "zus12873", "NativeMetal", "40ca63fee5a90b91495782f2179745068982b475", None),
    ("UniXNU/drivers/DarwinBoot", "zus12873", "DarwinBoot", "d4caa2cfac31975b80b1bd7f2c2e53e25ec55dfa", None),
    ("UniXNU/kits/ArmSmmu4K", "zus12873", "ArmSmmu4K", "1ed0093b003d6f90cbd2f93f01f2c27cb4afeaec", None),
    ("UniXNU/drivers/Adreno740", "zus12873", "Adreno740", "0bd6c5e4528833401bd635224862c3f111587866", None),
    ("UniXNU/drivers/AdrenoMetal", "zus12873", "AdrenoMetal", "a28c12ee2abee7ad6297c43f54a2629a6c3c33d1", None),
    ("UniXNU/drivers/AppleKeyStoreState", "zus12873", "AppleKeyStoreState", "f08daaacce161c5eb462c5fc29fc3aded248e1a9", None),
    ("UniXNU/drivers/ArmCpu", "zus12873", "ArmCpu", "13a27d44b1693cfe9073af6ab6264f8a307eccf7", None),
    ("UniXNU/drivers/ArmDTPlatform", "zus12873", "ArmDTPlatform", "8491e9868afb0571385a875a9c1a4cb3f0dadd18", None),
    ("UniXNU/drivers/ArmVirtPlatform", "UniXNU", "ArmVirtPlatform", "d1423a8bceac4be0478a93d9173587111c040084", None),
    ("UniXNU/drivers/GopFramebuffer", "zus12873", "GopFramebuffer", "0bf473b11adca6264a81507e8af463fd414ac37c", None),
    ("UniXNU/drivers/NativeMetal", "zus12873", "NativeMetal", "40ca63fee5a90b91495782f2179745068982b475", None),
    ("UniXNU/drivers/NativeIOA2Audio", "UniXNU", "NativeIOA2Audio", "b96ef3d69b65cd8a63dbb682481dc4711539c235", None),
    ("UniXNU/drivers/QcomBaseband", "UniXNU", "QcomBaseband", "22109ca67af785d751fa671517085ed6903aa885", None),
    ("UniXNU/drivers/QcomGeniSpi", "UniXNU", "QcomGeniSpi", "d73c35bae52f2404477c352239920ca5df8fba01", None),
    ("UniXNU/drivers/QcomSdx70Baseband", "UniXNU", "QcomSdx70Baseband", "d9af5fa67daa0610aaed5bac454368c83d170ce0", None),
    ("UniXNU/drivers/RamBlock", "zus12873", "RamBlock", "847e7207056bd9d2b93543b43cc272fdf6ebf57d", None),
    ("UniXNU/drivers/SoftwareAES", "zus12873", "SoftwareAES", "f0a748968973a1eb865d431e358cf1be902dbb11", None),
    ("UniXNU/drivers/VirtioMmioBlock", "UniXNU", "VirtioMmioBlock", "4e1013eb8c45077b57f8d38d61b389fe899ea1c3", None),
    ("UniXNU/drivers/VirtioMmioConsole", "UniXNU", "VirtioMmioConsole", "70253216890b2afcaa6333948726f896f84fc757", None),
    ("UniXNU/kits/AdrenoFirmware", "UniXNU", "AdrenoFirmware", "20ad3d7aca14bd46aecab6335c780f5413fa054b", None),
    ("UniXNU/kits/AdrenoPM4", "UniXNU", "AdrenoPM4", "282606b528b2595bc4274ea7490b62b323f35a5f", None),
    ("UniXNU/kits/AirNir", "UniXNU", "AirNir", "69ae6f36124e8fa941351dfc6667f7293d95d797", None),
    ("UniXNU/kits/VerifiedRoot", "UniXNU", "VerifiedRoot", "974f043d0c71ba2e60331483a41c6c6d35274ee3", None),
    ("UniXNU/kits/XnuPrelink", "zus12873", "XnuPrelink", "0ac4483f0ae82dda136c6fb831e43ddeb7924c30", None),
    ("UniXNU-sheng/drivers/QcaBluetooth", "zus12873", "QcaBluetooth", "2e10ce0cb3282d24ba511dc3ac11b9d108ec2073", None),
    ("UniXNU-sheng/drivers/QcomCamera", "UniXNU", "QcomCamera", "e84684dd850a3c9e4bd5dd3c1ed680af861c92af", None),
    ("UniXNU-sheng/drivers/QcomDwc3", "UniXNU", "QcomDwc3", "61dec8a73bf578217fca406339cb4948a5466fa8", None),
    ("UniXNU-sheng/drivers/QcomIris", "UniXNU", "QcomIris", "d037ff989b174053979275f0cb444811fa397c86", None),
    ("UniXNU-sheng/drivers/ShengHidInput", "zus12873", "ShengHidInput", "57ad33add7ec79c129c0c657307e009c2f09ff3a", None),
    ("UniXNU-sheng/drivers/ShengNovatekTouch", "zus12873", "ShengNovatekTouch", "3a7a0be1334fbebaea5081400e2d5481de4a26b4", None),
    ("UniXNU-sheng/drivers/ShengPreflight", "UniXNU", "ShengPreflight", "9cfc8d2c8d77f2008ba228fa6eff83d2c7ab7fd2", None),
    ("UniXNU-sheng/drivers/ShengUfs", "zus12873", "ShengUfs", "d9cdb02ce0f9a601224612cbbc791dc71c101801", None),
    ("UniXNU-sheng/drivers/Ath12kWifi", "zus12873", "Ath12kWifi", "aa9a1b024ffb5ca782fda6a4f43c23e32f5383af", None),
)


def run(cmd: list[str], cwd: Path, *, network: bool = False) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if network:
        env.update(
            GIT_CONFIG_COUNT="2",
            GIT_CONFIG_KEY_0="http.lowSpeedLimit",
            GIT_CONFIG_VALUE_0="1000",
            GIT_CONFIG_KEY_1="http.lowSpeedTime",
            GIT_CONFIG_VALUE_1="180",
        )
    return subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True)


def git(directory: Path, *args: str, network: bool = False, check: bool = True) -> str:
    attempts = 6 if network else 1
    last = ""
    for attempt in range(1, attempts + 1):
        result = run(["git", "-C", str(directory), *args], directory, network=network)
        if result.returncode == 0:
            return result.stdout.strip()
        last = (result.stderr.strip() or result.stdout.strip()).splitlines()[-1][:240]
        if attempt < attempts:
            print(f"    retry {attempt}/5: {last}", flush=True)
            time.sleep(min(attempt * 3, 15))
    if check:
        raise RuntimeError(f"git {' '.join(args[:4])}: {last}")
    return ""


def restore_one(pin: tuple[str, str, str, str, str | None], target: Path) -> tuple[str, str | None]:
    rel, owner, repo, commit, fallback_ref = pin
    directory = target / rel
    directory.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://github.com/{owner}/{repo}.git"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        if not (directory / ".git").exists():
            git(directory, "init", "-q")
        git(directory, "remote", "add", "origin", url, check=False)
        git(directory, "remote", "set-url", "origin", url)

        current = git(directory, "rev-parse", "HEAD", check=False)
        if current == commit:
            return rel, None

        if not git(directory, "cat-file", "-e", f"{commit}^{{commit}}", check=False):
            fetched = run(
                ["git", "-C", str(directory), "fetch", "--depth", "1", "origin", commit],
                directory,
                network=True,
            )
            if fetched.returncode != 0 and fallback_ref:
                git(directory, "fetch", "--depth", "40", "origin", fallback_ref, network=True)
            elif fetched.returncode != 0:
                git(directory, "fetch", "--depth", "1", "origin", commit, network=True)

        git(directory, "checkout", "-q", "--detach", commit)
        actual = git(directory, "rev-parse", "HEAD")
        if actual != commit:
            return rel, f"expected {commit}, got {actual}"
        return rel, None
    except Exception as exc:  # noqa: BLE001
        return rel, str(exc)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("target", type=Path)
    parser.add_argument("--jobs", type=int, default=8)
    args = parser.parse_args()
    args.target.mkdir(parents=True, exist_ok=True)

    failed: list[tuple[str, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = {pool.submit(restore_one, pin, args.target): pin for pin in PINS}
        for future in concurrent.futures.as_completed(futures):
            rel, error = future.result()
            if error:
                print(f"[FAIL] {rel}: {error}", flush=True)
                failed.append((rel, error))
            else:
                print(f"[ OK ] {rel}", flush=True)
    if failed:
        print(f"{len(failed)} repositories failed", file=sys.stderr)
        return 1
    print(f"Restored {len(PINS)} pinned repositories into {args.target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
