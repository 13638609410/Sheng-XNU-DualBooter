#!/usr/bin/env python3
"""Apply the open multi-layer DPU motion fixes from UniXNU-sheng #355 and NativeMetal #153.

These patches are local experiments until the two upstream PRs merge:
  * UniXNU-sheng #355: pair the GOP frontend, share cursor/desktop flushes,
    reuse stable video routes and write the expected local LCD frontend hashes.
  * NativeMetal #153: order serial buffer writes and overlapping GMEM
    framebuffer fetches on Adreno 740.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PATCH_DIR = ROOT / "patches/fix-dpu-multilayer"
DEVICE_PATCH = PATCH_DIR / "unixnu-sheng-pr355.patch"
NATIVEMETAL_PATCH = PATCH_DIR / "nativemetal-pr153.patch"

DEVICE_FILES = (
    Path("package/ShengDpu9Backend.cpp"),
    Path("scripts/build-gop-legacy-display-27.py"),
)
NATIVEMETAL_FILES = (
    Path("cpp/pm4-a740/src/emitter.cpp"),
    Path("objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm"),
)


class PatchError(RuntimeError):
    pass


def git_apply(repo: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), "apply", *args],
        text=True,
        capture_output=True,
        check=False,
    )


def apply_patch(repo: Path, patch: Path, expected_files: tuple[Path, ...]) -> str:
    if not repo.is_dir():
        raise PatchError(f"patch target directory not found: {repo}")
    for expected in expected_files:
        if not (repo / expected).is_file():
            raise PatchError(f"patch target file not found: {repo / expected}")
    if not patch.is_file():
        raise PatchError(f"patch file not found: {patch}")

    check = git_apply(repo, ["--check", str(patch)])
    if check.returncode == 0:
        applied = git_apply(repo, [str(patch)])
        if applied.returncode != 0:
            raise PatchError(f"git apply failed for {patch}: {applied.stderr.strip()}")
        return "applied"

    reverse = git_apply(repo, ["--reverse", "--check", str(patch)])
    if reverse.returncode == 0:
        return "already applied"

    raise PatchError(
        f"patch does not apply cleanly to {repo}: {patch}\n{check.stderr.strip()}"
    )


def resolve_nativemetal(device: Path) -> Path:
    for name in ("NATIVE_METAL_DIR", "UNIXNU_NATIVEMETAL_DIR"):
        value = os.environ.get(name)
        if value:
            return Path(value).resolve()
    return (device.resolve().parent / "NativeMetal").resolve()


def apply_all(device: Path, nativemetal: Path) -> list[tuple[str, str]]:
    device = device.resolve()
    nativemetal = nativemetal.resolve()
    return [
        ("unixnu-sheng", apply_patch(device, DEVICE_PATCH, DEVICE_FILES)),
        ("nativemetal", apply_patch(nativemetal, NATIVEMETAL_PATCH, NATIVEMETAL_FILES)),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("device", type=Path, help="UniXNU-sheng checkout")
    parser.add_argument("--nativemetal", type=Path, default=None,
                        help="NativeMetal checkout (default: NATIVE_METAL_DIR or sibling NativeMetal)")
    args = parser.parse_args(argv)
    nativemetal = args.nativemetal or resolve_nativemetal(args.device)
    try:
        results = apply_all(args.device, nativemetal)
    except (PatchError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for name, status in results:
        print(f"dpu-multilayer {name}: {status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
