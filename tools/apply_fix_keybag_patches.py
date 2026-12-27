#!/usr/bin/env python3
"""Apply the per-user AppleKeyStoreState state-semantics patch to a UniXNU checkout.

The patch applies after the fix-lock-state and fix-touchid AppleKeyStoreState
patches: it decouples per-user keybag support from the macOS NotFound
compatibility workaround and adds runtime per-user lock/state tracking.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PATCH_DIR = ROOT / "patches/fix-keybag"
PATCH = PATCH_DIR / "applekeystorestate-per-user-state.patch"
EXPECTED_FILES = (
    Path("NativeKeyStoreEvents.cpp"),
    Path("NativeKeyStoreKeybag.h"),
)
DEVICE_PATCH = PATCH_DIR / "unixnu-sheng-aks-per-user-enabled.patch"
DEVICE_EXPECTED_FILES = (
    Path("package/KeyStoreProbe.cpp"),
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


def apply_patch(repo: Path, patch: Path = PATCH,
                expected_files: tuple[Path, ...] = EXPECTED_FILES) -> str:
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


def apply_device_patch(device: Path) -> str:
    """Provide the board callback the driver's weak import needs on static arm64e links."""
    return apply_patch(device, DEVICE_PATCH, DEVICE_EXPECTED_FILES)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("unixnu", type=Path, help="UniXNU core checkout")
    args = parser.parse_args(argv)

    repo = (args.unixnu / "drivers/AppleKeyStoreState").resolve()
    try:
        status = apply_patch(repo)
        print(f"{PATCH.name}: {status} ({repo})")
        return 0
    except (PatchError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
