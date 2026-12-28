#!/usr/bin/env python3
"""Apply the macOS built-in LCD visibility patches for sheng.

UniXNU/drivers/GopFramebuffer/NativeLegacyDisplay.cpp presents an accepted
metaclass name (IOMobileFramebufferShim/AppleCLCD2/AppleCLCD) above the existing
NativeLegacyDisplay class so System Information can identify the built-in
display. No original IOMobileFramebufferLegacy or IOService conformance is
removed. UniXNU-sheng/package/GpuPowerProbe.cpp marks the published sgx service
with device_type "sgx" so SPDisplaysReporter runs its display scan.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PATCH_DIR = ROOT / "patches/fix-lcd"
DRIVER_PATCH = PATCH_DIR / "gopframebuffer-macos-display-identity.patch"
DEVICE_PATCH = PATCH_DIR / "unixnu-sheng-sgx-device-type.patch"
DRIVER_FILES = (Path("NativeLegacyDisplay.cpp"),)
DEVICE_FILES = (Path("package/GpuPowerProbe.cpp"),)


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


def apply_all(unixnu: Path) -> list[tuple[str, str]]:
    driver = unixnu.resolve() / "drivers/GopFramebuffer"
    return [("gopframebuffer", apply_patch(driver, DRIVER_PATCH, DRIVER_FILES))]


def apply_device_patch(sheng: Path) -> str:
    return apply_patch(sheng.resolve(), DEVICE_PATCH, DEVICE_FILES)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("unixnu", type=Path, help="UniXNU core checkout")
    args = parser.parse_args(argv)
    try:
        results = apply_all(args.unixnu)
    except (PatchError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for name, status in results:
        print(f"fix-lcd {name}: {status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
