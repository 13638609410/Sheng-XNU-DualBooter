#!/usr/bin/env python3
"""Local build-cache helpers for 编译双启动镜像.command.

Local-only optimization; it does not change the tracked upstream build scripts
in the repository.  It injects a content-fingerprint object cache into two
scripts in the local work tree and computes a runtime-addon stamp from the
files that actually feed build-boot-runtime.py.
"""
from __future__ import annotations

import argparse
import hashlib
import subprocess
from pathlib import Path

MARKER = "# [local-build-cache]"

GOP_CACHE_CODE = r'''# [local-build-cache] skip unchanged board/component objects
_LOCAL_CACHE_HEADER_DIGEST = None
_LOCAL_CACHE_HEADER_MTIME = None
_LOCAL_CACHE_STATIC_ROOTS = (
    ROOT / 'kits/sheng', ROOT / 'kits/Sm8550Platform', ROOT / 'kits/ArmSmmu4K',
    ROOT / 'kits/AdrenoPM4', ROOT / 'kits/AdrenoFirmware',
    ROOT / 'drivers/AppleKeyStoreState', ROOT / 'drivers/GopFramebuffer',
    ROOT / 'drivers/Adreno740', ROOT / 'drivers/QcomDwc3', ROOT / 'drivers/QcomIris',
    ROOT / 'drivers/NativeIOA2Audio', ROOT / 'drivers/Ath12kWifi',
    ROOT / 'drivers/ShengNovatekTouch', ROOT / 'drivers/ShengHidInput',
    ROOT / 'drivers/QcaBluetooth', ROOT / 'drivers/QcomCamera',
    ROOT / 'drivers/SoftwareAES', ROOT / 'drivers/NativeKeyStoreEvents',
    ROOT / 'build', ROOT / '.cache/IONetworkingFamily-188',
)


def _local_cache_headers():
    global _LOCAL_CACHE_HEADER_DIGEST
    if _LOCAL_CACHE_HEADER_DIGEST is not None:
        return _LOCAL_CACHE_HEADER_DIGEST
    h = hashlib.sha256()
    for base in _LOCAL_CACHE_STATIC_ROOTS + (OUT,):
        if not base.exists():
            continue
        for path in sorted(base.rglob('*')):
            if path.is_file() and path.suffix in ('.h', '.hpp', '.hh', '.inc') and '.git' not in path.parts:
                h.update(str(path.relative_to(ROOT)).encode())
                h.update(b'\0')
                h.update(path.read_bytes())
    for extra in (ROOT.parent / 'xnu-inputs.json', ROOT.parent / '.config'):
        if extra.is_file():
            h.update(str(extra.name).encode())
            h.update(extra.read_bytes())
    _LOCAL_CACHE_HEADER_DIGEST = h.hexdigest()
    return _LOCAL_CACHE_HEADER_DIGEST


def _local_cache_header_mtime():
    global _LOCAL_CACHE_HEADER_MTIME
    if _LOCAL_CACHE_HEADER_MTIME is not None:
        return _LOCAL_CACHE_HEADER_MTIME
    latest = 0
    for base in _LOCAL_CACHE_STATIC_ROOTS + (OUT,):
        if not base.exists():
            continue
        for path in base.rglob('*'):
            if path.is_file() and path.suffix in ('.h', '.hpp', '.hh', '.inc') and '.git' not in path.parts:
                try:
                    latest = max(latest, path.stat().st_mtime_ns)
                except OSError:
                    pass
    for extra in (ROOT.parent / 'xnu-inputs.json', ROOT.parent / '.config'):
        if extra.is_file():
            try:
                latest = max(latest, extra.stat().st_mtime_ns)
            except OSError:
                pass
    _LOCAL_CACHE_HEADER_MTIME = latest
    return latest


def _local_compile_cached(cmd, src, dst, cwd):
    dst = Path(dst)
    stamp_path = Path(str(dst) + '.local-cache.sha256')
    h = hashlib.sha256(_local_cache_headers().encode())
    h.update(Path(src).read_bytes())
    h.update(b'\0'.join(str(x).encode() for x in cmd))
    try:
        st = os.stat(cmd[0])
        h.update(f'{cmd[0]}:{st.st_size}:{st.st_mtime_ns}'.encode())
    except OSError:
        pass
    key = h.hexdigest()
    if dst.is_file() and stamp_path.is_file():
        try:
            if stamp_path.read_text().strip() == key:
                return
        except OSError:
            pass
    if dst.is_file() and not stamp_path.is_file():
        try:
            dst_mtime = dst.stat().st_mtime_ns
            if Path(src).stat().st_mtime_ns <= dst_mtime and _local_cache_header_mtime() <= dst_mtime:
                stamp_path.write_text(key + '\n')
                return
        except OSError:
            pass
    run(cmd, cwd=cwd)
    if dst.is_file():
        try:
            stamp_path.write_text(key + '\n')
        except OSError:
            pass
'''

ARM_CACHE_CODE = r'''# [local-build-cache] skip unchanged platform-driver object
_LOCAL_HEADER_DIGEST = None
_LOCAL_HEADER_MTIME = None
_LOCAL_STATIC_ROOTS = (
    ROOT / 'drivers/GopFramebuffer', ROOT / 'drivers/AppleKeyStoreState',
    ROOT / 'drivers/AdrenoMetal', ROOT / 'drivers/Adreno740',
    ROOT / 'drivers/VirtioMmioConsole', ROOT / 'drivers/VirtioMmioBlock',
    ROOT / 'drivers/NativeIOA2Audio', ROOT / 'drivers/Ath12kWifi',
    ROOT / 'drivers/ShengHidInput', ROOT / 'drivers/QcaBluetooth',
    ROOT / 'drivers/QcomDwc3', ROOT / 'drivers/QcomIris',
    ROOT / 'kits/sheng', ROOT / 'kits/Sm8550Platform', ROOT / 'kits/ArmSmmu4K',
    ROOT / 'kits/AdrenoPM4', ROOT / 'kits/AdrenoFirmware',
    ROOT / 'build',
)


def _local_headers():
    global _LOCAL_HEADER_DIGEST
    if _LOCAL_HEADER_DIGEST is not None:
        return _LOCAL_HEADER_DIGEST
    h = hashlib.sha256()
    roots = list(_LOCAL_STATIC_ROOTS)
    if out not in roots:
        roots.append(out)
    for base in roots:
        if not base.exists():
            continue
        for path in sorted(base.rglob('*')):
            if path.is_file() and path.suffix in ('.h', '.hpp', '.hh', '.inc') and '.git' not in path.parts:
                h.update(str(path.relative_to(ROOT)).encode())
                h.update(b'\0')
                h.update(path.read_bytes())
    for extra in (ROOT.parent / 'xnu-inputs.json', ROOT.parent / '.config'):
        if extra.is_file():
            h.update(str(extra.name).encode())
            h.update(extra.read_bytes())
    _LOCAL_HEADER_DIGEST = h.hexdigest()
    return _LOCAL_HEADER_DIGEST


def _local_header_mtime():
    global _LOCAL_HEADER_MTIME
    if _LOCAL_HEADER_MTIME is not None:
        return _LOCAL_HEADER_MTIME
    latest = 0
    roots = list(_LOCAL_STATIC_ROOTS)
    if out not in roots:
        roots.append(out)
    for base in roots:
        if not base.exists():
            continue
        for path in base.rglob('*'):
            if path.is_file() and path.suffix in ('.h', '.hpp', '.hh', '.inc') and '.git' not in path.parts:
                try:
                    latest = max(latest, path.stat().st_mtime_ns)
                except OSError:
                    pass
    for extra in (ROOT.parent / 'xnu-inputs.json', ROOT.parent / '.config'):
        if extra.is_file():
            try:
                latest = max(latest, extra.stat().st_mtime_ns)
            except OSError:
                pass
    _LOCAL_HEADER_MTIME = latest
    return latest
'''


def _patch_gop_script(path: Path) -> bool:
    text = path.read_text()
    if MARKER in text:
        return False
    anchor = "def sha(p):\n    return hashlib.sha256(Path(p).read_bytes()).hexdigest()\n"
    if text.count(anchor) != 1:
        raise SystemExit(f"{path}: cannot find unique sha() anchor")
    text = text.replace(anchor, anchor + "\n\n" + GOP_CACHE_CODE, 1)
    if text.count("    run(cmd, cwd=r['directory'])") < 1:
        raise SystemExit(f"{path}: compile_cpp call anchors missing")
    text = text.replace("    run(cmd, cwd=r['directory'])",
                        "    _local_compile_cached(cmd, src, dst, r['directory'])")
    if text.count("    run(cmd, cwd=rc['directory'])") != 1:
        raise SystemExit(f"{path}: compile_c call anchor missing")
    text = text.replace("    run(cmd, cwd=rc['directory'])",
                        "    _local_compile_cached(cmd, src, dst, rc['directory'])")
    path.write_text(text)
    return True


def _patch_arm_script(path: Path) -> bool:
    text = path.read_text()
    if MARKER in text:
        return False
    old_imports = "import argparse\nimport json\nimport tomllib\n"
    new_imports = "import argparse\nimport hashlib\nimport json\nimport os\nimport tomllib\n"
    if old_imports not in text:
        raise SystemExit(f"{path}: import anchor missing")
    text = text.replace(old_imports, new_imports, 1)
    anchor = "destination = out / (component + '.o')\narguments = record['arguments']\n"
    if text.count(anchor) != 1:
        raise SystemExit(f"{path}: destination anchor missing")
    text = text.replace(anchor, "destination = out / (component + '.o')\n\n" + ARM_CACHE_CODE + "\n\narguments = record['arguments']\n", 1)
    old_run = """(out / 'compile-command.json').write_text(json.dumps(command, indent=2) + '\\n')
result = subprocess.run(command, cwd=record['directory'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
(out / 'compile.log').write_text(result.stdout)
if result.returncode:
    raise SystemExit(result.stdout[-3500:])
check_object(destination.read_bytes(), component)
"""
    new_run = """(out / 'compile-command.json').write_text(json.dumps(command, indent=2) + '\\n')
stamp_path = Path(str(destination) + '.local-cache.sha256')
key_hash = hashlib.sha256(_local_headers().encode())
key_hash.update(source.read_bytes())
key_hash.update(b'\\0'.join(str(x).encode() for x in command))
try:
    st = os.stat(command[0])
    key_hash.update(f'{command[0]}:{st.st_size}:{st.st_mtime_ns}'.encode())
except OSError:
    pass
cache_key = key_hash.hexdigest()
cached = destination.is_file() and stamp_path.is_file() and stamp_path.read_text().strip() == cache_key
if not cached and destination.is_file() and not stamp_path.is_file():
    try:
        dst_mtime = destination.stat().st_mtime_ns
        cached = source.stat().st_mtime_ns <= dst_mtime and _local_header_mtime() <= dst_mtime
    except OSError:
        cached = False
if not cached:
    result = subprocess.run(command, cwd=record['directory'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (out / 'compile.log').write_text(result.stdout)
    if result.returncode:
        raise SystemExit(result.stdout[-3500:])
if destination.is_file() and not (stamp_path.is_file() and stamp_path.read_text().strip() == cache_key):
    stamp_path.write_text(cache_key + '\\n')
check_object(destination.read_bytes(), component)
"""
    if text.count(old_run) != 1:
        raise SystemExit(f"{path}: compile block anchor missing")
    text = text.replace(old_run, new_run, 1)
    path.write_text(text)
    return True


def patch_scripts(work: Path, tree: Path | None) -> None:
    targets = [
        (work / "UniXNU-sheng/scripts/build-gop-legacy-display-27.py", _patch_gop_script),
        (work / "UniXNU/scripts/build-arm-driver.py", _patch_arm_script),
    ]
    if tree is not None:
        targets += [
            (tree / "scripts/build-gop-legacy-display-27.py", _patch_gop_script),
            (tree / "scripts/build-arm-driver.py", _patch_arm_script),
        ]
    for path, patcher in targets:
        if path.is_file():
            if patcher(path):
                print(f"[local-build-cache] patched {path}")
        elif path.parent.parent == work / "UniXNU-sheng" or path.parent.parent == work / "UniXNU":
            raise SystemExit(f"[local-build-cache] missing build script: {path}")


def _hash_file(h: hashlib._Hash, path: Path, root: Path) -> None:
    h.update(str(path.relative_to(root)).encode())
    h.update(b"\0")
    h.update(path.read_bytes())
    h.update(b"\0")


def _hash_tree(h: hashlib._Hash, root: Path, *, suffixes: tuple[str, ...] | None = None,
               skip_dirs: tuple[str, ...] = (), skip_files: tuple[str, ...] = ()) -> None:
    if not root.is_dir():
        return
    h.update(b"root:" + root.name.encode() + b"\0")
    skipped = set(skip_dirs)
    skipped_files = set(skip_files)
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in skipped or part == "__pycache__" for part in rel.parts):
            continue
        if path.name == ".DS_Store" or str(rel) in skipped_files:
            continue
        if suffixes is not None and path.suffix not in suffixes:
            continue
        _hash_file(h, path, root)


def _hash_git_state(h: hashlib._Hash, repo: Path) -> None:
    if not (repo / ".git").exists():
        return
    for args in (["rev-parse", "HEAD"], ["status", "--porcelain"], ["diff", "--binary", "HEAD"]):
        result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False)
        h.update(repo.name.encode())
        h.update(b"\0")
        h.update(result.stdout)
        h.update(b"\0")


def runtime_stamp(work: Path, os_name: str, page_size: str) -> str:
    h = hashlib.sha256()
    h.update(f"runtime-inputs-v1:{os_name}:{page_size}\n".encode())
    _hash_tree(h, work / "UniXNU/scripts", skip_dirs=(".git",),
               skip_files=("build-arm-driver.py",))
    _hash_tree(h, work / "UniXNU/drivers/Adreno740", suffixes=(".h", ".hpp"),
               skip_dirs=(".git", "build", "out"))
    _hash_tree(h, work / "UniXNU/drivers/GopFramebuffer", suffixes=(".h", ".hpp"),
               skip_dirs=(".git", "build", "out"))
    _hash_tree(h, work / "UniXNU/profiles/os", skip_dirs=(".git",))
    _hash_tree(h, work / "UniXNU-sheng/scripts", skip_dirs=(".git",),
               skip_files=("build-gop-legacy-display-27.py",))
    _hash_tree(h, work / "UniXNU-sheng/hal")
    _hash_tree(h, work / "UniXNU-sheng/package", suffixes=(".h", ".hpp"),
               skip_dirs=("tests", ".git", "out"))
    _hash_tree(h, work / "UniXNU-sheng/drivers/NativeTouchID", skip_dirs=(".git",))
    _hash_tree(h, work / "UniXNU-sheng/drivers/QcaBluetooth", skip_dirs=(".git", "out"))
    _hash_tree(h, work / "UniXNU-sheng/drivers/AdrenoMetal", skip_dirs=(".git", "build", "out"))
    _hash_tree(h, work / "UniXNU-sheng/firmware/fingerprint")
    _hash_tree(h, work / "NativeMetal", skip_dirs=(".git", "build", "target"))
    board = work / "UniXNU-sheng/board.toml"
    if board.is_file():
        _hash_file(h, board, work)
    _hash_git_state(h, work / "UniXNU-sheng/drivers/Ath12kWifi")
    return h.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    patch = sub.add_parser("patch-scripts")
    patch.add_argument("--work", type=Path, required=True)
    patch.add_argument("--tree", type=Path)
    stamp = sub.add_parser("runtime-stamp")
    stamp.add_argument("--work", type=Path, required=True)
    stamp.add_argument("--os", default="macos")
    stamp.add_argument("--page-size", default="16k")
    args = parser.parse_args(argv)
    if args.command == "patch-scripts":
        patch_scripts(args.work.resolve(), args.tree.resolve() if args.tree else None)
        return 0
    print(runtime_stamp(args.work.resolve(), args.os, args.page_size))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
