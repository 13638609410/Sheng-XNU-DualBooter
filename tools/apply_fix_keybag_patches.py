#!/usr/bin/env python3
"""Apply the per-user AppleKeyStoreState state-semantics patch to a UniXNU checkout.

The patch applies after the fix-lock-state and fix-touchid AppleKeyStoreState
patches: it decouples per-user keybag support from the macOS NotFound
compatibility workaround and adds runtime per-user lock/state tracking.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PATCH_DIR = ROOT / "patches/fix-keybag"
TARGET_SECTION = "os_overrides.macos-27.3-26C5035r.payload"
TEST_BOOT_ARG = "aks-user-notfound=1"
PATCH = PATCH_DIR / "applekeystorestate-per-user-state.patch"
ACM_VERIFY_PATCH = PATCH_DIR / "applekeystorestate-mkb-acm-verify.patch"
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


def _section_name(header: str) -> str:
    return "".join(header.replace('"', "").split())


def patch_board_text(text: str) -> str:
    """Keep the macOS payload at the stable aks-user-notfound=1 baseline."""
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
        elif section == TARGET_SECTION:
            match = re.match(r'^(\s*"?kernel_args"?\s*=\s*\[)(.*)(\].*)$', body)
            if match:
                found += 1
                if found > 1:
                    raise PatchError("board.toml: duplicate macOS payload kernel_args")
                content = match.group(2)
                current = re.search(r'"aks-user-notfound=([01])"', content)
                if current is None:
                    trimmed = content.rstrip()
                    if trimmed.strip():
                        body = match.group(1) + trimmed + f', "{TEST_BOOT_ARG}"' + match.group(3)
                    else:
                        body = match.group(1) + f'"{TEST_BOOT_ARG}"' + match.group(3)
                    changed = True
                elif current.group(1) != "1":
                    body = match.group(1) + content[:current.start()] + f'"{TEST_BOOT_ARG}"' + content[current.end():] + match.group(3)
                    changed = True
        out.append(body + newline)
    if found == 0 or not changed:
        return text
    patched = "".join(out)
    try:
        parsed = tomllib.loads(patched)
    except tomllib.TOMLDecodeError as exc:
        raise PatchError(f"board.toml is not valid TOML after {TEST_BOOT_ARG} patch: {exc}") from exc
    args = (
        parsed.get("os_overrides", {})
        .get("macos-27.3-26C5035r", {})
        .get("payload", {})
        .get("kernel_args", [])
    )
    if args.count(TEST_BOOT_ARG) != 1 or "aks-user-notfound=0" in args:
        raise PatchError(f"board.toml {TEST_BOOT_ARG} validation failed (kernel args length {sum(len(x) for x in args) + max(0, len(args) - 1)})")
    return patched


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("unixnu", type=Path, help="UniXNU core checkout")
    args = parser.parse_args(argv)

    repo = (args.unixnu / "drivers/AppleKeyStoreState").resolve()
    try:
        try:
            status = apply_patch(repo)
        except PatchError:
            # The per-user patch may be applied and then extended by ACM_VERIFY_PATCH; its reverse check no longer
            # matches once the extended files changed, but the ACM patch's reverse check still proves both are in.
            acm_status = apply_patch(repo, ACM_VERIFY_PATCH, EXPECTED_FILES)
            if acm_status != "already applied":
                raise
            status = "already applied"
        else:
            acm_status = apply_patch(repo, ACM_VERIFY_PATCH, EXPECTED_FILES)
        print(f"{PATCH.name}: {status} ({repo})")
        print(f"{ACM_VERIFY_PATCH.name}: {acm_status} ({repo})")
        return 0
    except (PatchError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
