#!/usr/bin/env python3
"""Apply the Ath12kWifi workqueue recovery patch.

Firmware crash recovery runs on the single WiFi dispatcher. A wait inside a
work item can pump the recovery work that cancels the same work item; Linux
would block on another thread, but here the work item is on the current stack
and cannot finish. `lx_cancel_work_sync()`/`lx_cancel_delayed_sync()` used to
hit BUG_ON(is_running(work)), whose halt loop stopped the WiFi worker forever
until reboot. Log and return false for that self-cancel case instead.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PATCH_DIR = ROOT / "patches/fix-wifi-recovery"
DRIVER_PATCH = PATCH_DIR / "ath12kwifi-workqueue-recovery.patch"

DRIVER_FILES = (
    Path("shim/src/lx_rt.c"),
    Path("tests/runtime_test.c"),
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


def apply_all(device: Path) -> list[tuple[str, str]]:
    device = device.resolve()
    driver = device / "drivers/Ath12kWifi"
    return [
        ("ath12kwifi", apply_patch(driver, DRIVER_PATCH, DRIVER_FILES)),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("device", type=Path, help="UniXNU-sheng checkout")
    args = parser.parse_args(argv)
    try:
        results = apply_all(args.device)
    except (PatchError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for name, status in results:
        print(f"wifi-recovery {name}: {status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
