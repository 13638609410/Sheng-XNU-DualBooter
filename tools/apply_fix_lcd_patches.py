#!/usr/bin/env python3
"""Apply the macOS built-in LCD visibility and identity patches for sheng.

UniXNU/drivers/GopFramebuffer/NativeLegacyDisplay.cpp presents an accepted
metaclass name (IOMobileFramebufferShim/AppleCLCD2/AppleCLCD) above the existing
NativeLegacyDisplay class so System Information can identify the built-in
display, retains its IODisplay child, publishes the Xiaomi Pad 6S Pro 12.4
identity and 120/60 Hz timing elements. UniXNU/scripts/build-boot-runtime.py
ships the matching DisplayVendorID-610/DisplayProductID-8550 override plist.
UniXNU-sheng/package/GpuPowerProbe.cpp marks the published sgx service with
device_type "sgx" so SPDisplaysReporter runs its display scan.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PATCH_DIR = ROOT / "patches/fix-lcd"
DRIVER_PATCH = PATCH_DIR / "gopframebuffer-macos-display-identity.patch"
DRIVER_IDENTITY_REFRESH_PATCH = PATCH_DIR / "gopframebuffer-lcd-identity-refresh.patch"
RUNTIME_PATCH = PATCH_DIR / "unixnu-lcd-display-override.patch"
DEVICE_PATCH = PATCH_DIR / "unixnu-sheng-sgx-device-type.patch"
DEVICE_BACKLIGHT_PATCH = PATCH_DIR / "unixnu-sheng-backlight-900nits-diag.patch"
DEVICE_REFRESH_PATCH = PATCH_DIR / "unixnu-sheng-dpu9-refresh.patch"
DEVICE_POWER_WAKE_PATCH = PATCH_DIR / "unixnu-sheng-power-wake-display.patch"
DEVICE_FRONTEND_PATCH = PATCH_DIR / "unixnu-sheng-frontend-hashes.patch"
DRIVER_FILES = (Path("NativeLegacyDisplay.cpp"),)
RUNTIME_FILES = (Path("scripts/build-boot-runtime.py"),)
DEVICE_FILES = (Path("package/GpuPowerProbe.cpp"),)
DEVICE_BACKLIGHT_FILES = (Path("package/AppleARMBacklight.cpp"), Path("package/BootDiagExport.c"))
DEVICE_REFRESH_FILES = (
    Path("package/ShengDpu9Backend.cpp"),
    Path("package/ShengDisplayStandby.cpp"),
    Path("package/TouchProbe.cpp"),
    Path("package/BootDiagExport.c"),
)
DEVICE_POWER_WAKE_FILES = (Path("package/ButtonProbe.cpp"),)
DEVICE_FRONTEND_FILES = (Path("scripts/sheng_dpu9_frontend.py"),)
TARGET_PAYLOAD_SECTION = "os_overrides.macos-27.3-26C5035r.payload"
DISPLAY_BOOT_ARGS = (
    ("dpu-layers", "4"),      # four-layer DPU scanout with UniXNU-sheng #355 / NativeMetal #153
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


def _section_name(header: str) -> str:
    return "".join(header.replace('"', "").split())


def patch_board_text(text: str) -> str:
    """Use the four-layer DPU path on macOS with dpu-layers=4.

    UniXNU-sheng #355 and NativeMetal #153 fix cursor composition and window
    drag latency on the multi-layer path; select four layers explicitly and
    replace any forced single-layer boot argument.
    Boards without the macOS kernel_args list (minimal unit-test fixtures)
    are left unchanged.
    """
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    section = ""
    found = 0
    changed = False
    for raw in lines:
        newline = "\n" if raw.endswith("\n") else ""
        body = raw[:-1] if raw.endswith("\n") else raw
        stripped = body.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = _section_name(stripped[1:-1])
        elif section == TARGET_PAYLOAD_SECTION:
            match = re.match(r'^(\s*"?kernel_args"?\s*=\s*\[)(.*)(\].*)$', body)
            if match:
                found += 1
                if found > 1:
                    raise PatchError("board.toml: duplicate macOS payload kernel_args")
                try:
                    parsed_args = tomllib.loads("kernel_args = [" + match.group(2) + "]")["kernel_args"]
                except tomllib.TOMLDecodeError as exc:
                    raise PatchError(f"board.toml: invalid macOS kernel_args: {exc}") from exc
                if not isinstance(parsed_args, list) or not all(isinstance(v, str) for v in parsed_args):
                    raise PatchError("board.toml: macOS kernel_args must be a list of strings")
                args = list(parsed_args)
                before = list(args)
                for name, value in DISPLAY_BOOT_ARGS:
                    matches = [i for i, arg in enumerate(args) if arg == name or arg.startswith(name + "=")]
                    if matches:
                        args[matches[0]] = f"{name}={value}"
                        for i in reversed(matches[1:]):
                            del args[i]
                    else:
                        args.append(f"{name}={value}")
                if args != before:
                    if len(" ".join(args)) >= 1000:
                        raise PatchError("board.toml macOS kernel_args exceed the 1000-byte limit")
                    body = match.group(1) + ", ".join(f'"{arg}"' for arg in args) + match.group(3)
                    changed = True
        out.append(body + newline)
    if not changed:
        return text
    patched = "".join(out)
    try:
        parsed = tomllib.loads(patched)
    except tomllib.TOMLDecodeError as exc:
        raise PatchError(f"board.toml is not valid TOML after display boot-arg patch: {exc}") from exc
    kernel_args = (
        parsed.get("os_overrides", {})
        .get("macos-27.3-26C5035r", {})
        .get("payload", {})
        .get("kernel_args", [])
    )
    for name, value in DISPLAY_BOOT_ARGS:
        matches = [a for a in kernel_args if a == name or a.startswith(name + "=")]
        if matches != [f"{name}={value}"]:
            raise PatchError(f"board.toml {name}={value} validation failed")
    if len(" ".join(kernel_args)) >= 1000:
        raise PatchError("board.toml macOS kernel_args exceed the 1000-byte limit")
    return patched

def apply_all(unixnu: Path) -> list[tuple[str, str]]:
    root = unixnu.resolve()
    driver = root / "drivers/GopFramebuffer"
    return [
        ("gopframebuffer", apply_patch(driver, DRIVER_PATCH, DRIVER_FILES)),
        ("gopframebuffer-identity-refresh", apply_patch(driver, DRIVER_IDENTITY_REFRESH_PATCH, DRIVER_FILES)),
        ("unixnu-display-override", apply_patch(root, RUNTIME_PATCH, RUNTIME_FILES)),
    ]


def apply_device_patch(sheng: Path) -> str:
    return apply_patch(sheng.resolve(), DEVICE_PATCH, DEVICE_FILES)


def apply_device_backlight_patch(sheng: Path) -> str:
    return apply_patch(sheng.resolve(), DEVICE_BACKLIGHT_PATCH, DEVICE_BACKLIGHT_FILES)


def apply_device_refresh_patch(sheng: Path) -> str:
    return apply_patch(sheng.resolve(), DEVICE_REFRESH_PATCH, DEVICE_REFRESH_FILES)


def apply_device_power_wake_patch(sheng: Path) -> str:
    return apply_patch(sheng.resolve(), DEVICE_POWER_WAKE_PATCH, DEVICE_POWER_WAKE_FILES)


def apply_device_frontend_patch(sheng: Path) -> str:
    return apply_patch(sheng.resolve(), DEVICE_FRONTEND_PATCH, DEVICE_FRONTEND_FILES)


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
