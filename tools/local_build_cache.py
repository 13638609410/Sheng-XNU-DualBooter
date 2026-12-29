#!/usr/bin/env python3
"""Local build-cache helpers for 编译双启动镜像.command.

Local-only optimization; it does not change the tracked upstream build scripts
in the repository. It injects content-fingerprint script/object/archive caches
into the local work/tree build scripts and computes a runtime-addon stamp from
the files that actually feed build-boot-runtime.py.
"""
from __future__ import annotations

import argparse
import hashlib
import subprocess
from pathlib import Path

MARKER = "# [local-build-cache]"
CACHE_HEADER_MARKER = "# [local-build-cache] helpers v2"

CACHE_HELPERS = r'''# [local-build-cache] helpers v2
import hashlib as _lbc_hashlib
import os as _lbc_os
import shlex as _lbc_shlex
import sys as _lbc_sys
from pathlib import Path as _lbc_Path


def _lbc_file_digest(h, path, root=None):
    path = _lbc_Path(path)
    if root is not None:
        try:
            rel = str(path.relative_to(root))
        except ValueError:
            rel = str(path)
        h.update(rel.encode())
        h.update(b'\0')
    h.update(path.read_bytes())
    h.update(b'\0')


def _lbc_tree_digest(h, root, skip_dirs=('.git', 'build', 'out', 'target', '__pycache__'), suffixes=None):
    root = _lbc_Path(root)
    if root.is_file():
        _lbc_file_digest(h, root)
        return
    if not root.is_dir():
        return
    for path in sorted(root.rglob('*')):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in skip_dirs for part in rel.parts):
            continue
        if suffixes is not None and path.suffix not in suffixes:
            continue
        _lbc_file_digest(h, path, root)


def _lbc_env_digest(h, prefix='UNIXNU_'):
    for key in sorted(_lbc_os.environ):
        if key.startswith(prefix):
            h.update(key.encode())
            h.update(b'=')
            h.update(_lbc_os.environ[key].encode())
            h.update(b'\0')


def _lbc_dep_paths(dep, cwd):
    text = _lbc_Path(dep).read_text().replace(chr(92) + chr(10), '')
    if ':' in text:
        text = text.split(':', 1)[1]
    paths = []
    for name in _lbc_shlex.split(text):
        path = _lbc_Path(name)
        if not path.is_absolute():
            path = _lbc_Path(cwd) / path
        paths.append(path.resolve())
    return paths


def _local_compile_key(command, source, output, cwd):
    dep = _lbc_Path(output).with_suffix('.d')
    if not dep.is_file():
        return None
    h = _lbc_hashlib.sha256()
    h.update(b'\0'.join(str(x).encode() for x in command))
    source = _lbc_Path(source).resolve()
    deps = sorted({source, *_lbc_dep_paths(dep, cwd)}, key=str)
    for path in deps:
        if not path.is_file():
            return None
        h.update(str(path).encode())
        h.update(b'\0')
        h.update(path.read_bytes())
        h.update(b'\0')
    try:
        st = _lbc_os.stat(str(command[0]))
        h.update(f'{command[0]}:{st.st_size}:{st.st_mtime_ns}'.encode())
    except OSError:
        pass
    return h.hexdigest()


def _local_compile_skip(command, source, output, cwd):
    output = _lbc_Path(output)
    stamp = _lbc_Path(str(output) + '.local-cache.sha256')
    if not output.is_file() or not stamp.is_file():
        return False
    key = _local_compile_key(command, source, output, cwd)
    return key is not None and stamp.read_text().strip() == key


def _local_compile_save(command, source, output, cwd):
    key = _local_compile_key(command, source, output, cwd)
    if key:
        _lbc_Path(str(output) + '.local-cache.sha256').write_text(key + '\n')


def _local_tool_cache_info(command):
    command = [str(x) for x in command]
    if not command:
        return None, []
    tool = _lbc_Path(command[0]).name
    if tool == 'llvm-objcopy':
        positional = [x for x in command[1:] if not x.startswith('-')]
        if len(positional) >= 2:
            return positional[-1], [positional[-2]]
    elif command[0] == 'xcrun' and len(command) >= 4 and 'clang' in command[1:3] and '-c' in command and '-o' in command:
        out_index = command.index('-o')
        inputs = [x for x in command[1:out_index] if not x.startswith('-') and _lbc_Path(x).suffix in ('.s', '.S')]
        if len(inputs) == 1 and out_index + 1 < len(command):
            return command[out_index + 1], [inputs[0]]
    elif command[0] == 'xcrun' and len(command) >= 5 and command[1] == 'ar' and command[2] in ('rcs', 'rc'):
        return command[3], command[4:]
    elif tool == 'ar' and len(command) >= 4 and command[1] in ('rcs', 'rc'):
        return command[2], command[3:]
    return None, []


def _local_tool_key(command, inputs):
    command = [str(x) for x in command]
    h = _lbc_hashlib.sha256()
    h.update(b'\0'.join(x.encode() for x in command))
    h.update(b'\0')
    for path in sorted((_lbc_Path(x) for x in inputs), key=str):
        if not path.is_file():
            return None
        h.update(str(path.resolve()).encode())
        h.update(b'\0')
        h.update(path.read_bytes())
        h.update(b'\0')
    try:
        st = _lbc_os.stat(command[0])
        h.update(f'{command[0]}:{st.st_size}:{st.st_mtime_ns}'.encode())
    except OSError:
        pass
    return h.hexdigest()


def _local_tool_skip(command, inputs=None, output=None):
    if output is None:
        output, auto = _local_tool_cache_info(command)
        inputs = auto if inputs is None else inputs
    if not output or not inputs:
        return False
    output = _lbc_Path(output)
    stamp = _lbc_Path(str(output) + '.local-cache.sha256')
    if not output.is_file() or not stamp.is_file():
        return False
    key = _local_tool_key(command, inputs)
    return key is not None and stamp.read_text().strip() == key


def _local_tool_save(command, inputs=None, output=None):
    if output is None:
        output, auto = _local_tool_cache_info(command)
        inputs = auto if inputs is None else inputs
    if not output or not inputs:
        return False
    key = _local_tool_key(command, inputs)
    if key:
        _lbc_Path(str(output) + '.local-cache.sha256').write_text(key + '\n')
        return True
    return False
'''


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
    old_run = "def run(cmd, **kw):\n    return subprocess.check_output([str(x) for x in cmd], timeout=300, **kw)\n"
    new_run = """def run(cmd, **kw):
    _lbc_output, _lbc_inputs = _local_tool_cache_info(cmd)
    if _lbc_output and _lbc_inputs and _local_tool_skip(cmd, _lbc_inputs, _lbc_output):
        return "" if kw.get("text") or kw.get("universal_newlines") else b""
    _lbc_result = subprocess.check_output([str(x) for x in cmd], timeout=300, **kw)
    if _lbc_output and _lbc_inputs:
        _local_tool_save(cmd, _lbc_inputs, _lbc_output)
    return _lbc_result
"""
    if text.count(old_run) != 1:
        raise SystemExit(f"{path}: run() anchor missing")
    text = text.replace(old_run, new_run, 1)
    anchor = "def sha(p):\n    return hashlib.sha256(Path(p).read_bytes()).hexdigest()\n"
    if text.count(anchor) != 1:
        raise SystemExit(f"{path}: cannot find unique sha() anchor")
    text = text.replace(anchor, anchor + "\n\n" + CACHE_HELPERS + "\n\n" + GOP_CACHE_CODE, 1)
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
    text = text.replace(anchor, "destination = out / (component + '.o')\n\n" + CACHE_HELPERS + "\n\n" + ARM_CACHE_CODE + "\n\narguments = record['arguments']\n", 1)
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
    old_ar = """archive = out / ('lib' + identifier + '.a')
archive.unlink(missing_ok=True)
subprocess.run(['xcrun', 'ar', 'rcs', archive, destination], check=True)
"""
    new_ar = """archive = out / ('lib' + identifier + '.a')
_ar_cmd = ['xcrun', 'ar', 'rcs', archive, destination]
if not _local_tool_skip(_ar_cmd, [destination], archive):
    subprocess.run(_ar_cmd, check=True)
    _local_tool_save(_ar_cmd, [destination], archive)
"""
    if text.count(old_ar) != 1:
        raise SystemExit(f"{path}: archive anchor missing")
    text = text.replace(old_ar, new_ar, 1)
    path.write_text(text)
    return True


def _patch_corecrypto(path: Path) -> bool:
    text = path.read_text()
    if CACHE_HEADER_MARKER in text:
        return False
    root_anchor = "ROOT = Path(__file__).resolve().parents[1]\n"
    if text.count(root_anchor) != 1:
        raise SystemExit(f"{path}: ROOT anchor missing")
    text = text.replace(root_anchor, root_anchor + "\n" + CACHE_HELPERS + "\n", 1)
    args_anchor = "args = parser.parse_args()\n"
    if text.count(args_anchor) != 1:
        raise SystemExit(f"{path}: args anchor missing")
    block = """# [local-build-cache] corecrypto script cache
_lbc_h = _lbc_hashlib.sha256()
_lbc_h.update(b"corecrypto-v1\\n")
_lbc_tree_digest(_lbc_h, SOURCE, skip_dirs=(".git",), suffixes=(".c", ".h"))
_lbc_file_digest(_lbc_h, SOURCE / "corecrypto.xcodeproj/project.pbxproj") if (SOURCE / "corecrypto.xcodeproj/project.pbxproj").is_file() else None
for _lbc_root in (ROOT / ".cache/fakeroot/System/Library/Frameworks/Kernel.framework/Versions/A/Headers",
                  ROOT / ".cache/fakeroot/System/Library/Frameworks/Kernel.framework/Versions/A/PrivateHeaders"):
    _lbc_tree_digest(_lbc_h, _lbc_root, skip_dirs=(".git",), suffixes=(".h",))
for _lbc_p in (_lbc_Path(__file__), ROOT / "scripts/pbxproj.py", ROOT / "scripts/kernel_target.py",
               ROOT / "scripts/xnu_symbols.py",
               ROOT / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/link.filelist",
               ROOT / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/all-alias.exp"):
    if _lbc_p.is_file():
        _lbc_file_digest(_lbc_h, _lbc_p)
_lbc_env_digest(_lbc_h)
_lbc_h.update(b"\\0".join(x.encode() for x in _lbc_sys.argv[1:]))
_lbc_key = _lbc_h.hexdigest()
_lbc_variant = "-namespaced" if args.namespace else ""
_lbc_stamp = OUT / (".local-cache" + _lbc_variant + ".sha256")
_lbc_outputs = [OUT / ("libcorecrypto_kernel_noasm" + _lbc_variant + ".a"),
                OUT / ("build-report" + _lbc_variant + ".json"),
                OUT / ("compile-command" + _lbc_variant + ".json"),
                OUT / ("link-survey" + _lbc_variant + ".json"),
                OUT / "project.json"]
if args.namespace:
    _lbc_outputs += [OUT / "namespace.h", OUT / "libcorecrypto_kernel_noasm.a"]
if _lbc_stamp.is_file() and _lbc_stamp.read_text().strip() == _lbc_key and all(_lbc_p.is_file() for _lbc_p in _lbc_outputs):
    print("corecrypto: reused cached objects" + _lbc_variant, flush=True)
    raise SystemExit(0)
"""
    text = text.replace(args_anchor, args_anchor + block, 1)
    text += "\n_lbc_stamp.write_text(_lbc_key + '\\n')\n"
    path.write_text(text)
    return True


def _patch_libpthread(path: Path) -> bool:
    text = path.read_text()
    if CACHE_HEADER_MARKER in text:
        return False
    root_anchor = "ROOT = Path(__file__).resolve().parents[1]\n"
    if text.count(root_anchor) != 1:
        raise SystemExit(f"{path}: ROOT anchor missing")
    text = text.replace(root_anchor, root_anchor + "\n" + CACHE_HELPERS + "\n", 1)
    out_anchor = "OUT = ROOT / 'build/libpthread-kernel'\nOUT.mkdir(parents=True, exist_ok=True)\n"
    if text.count(out_anchor) != 1:
        raise SystemExit(f"{path}: OUT anchor missing")
    block = """# [local-build-cache] libpthread script cache
_lbc_h = _lbc_hashlib.sha256()
_lbc_h.update(b"libpthread-v1\\n")
_lbc_tree_digest(_lbc_h, SOURCE, skip_dirs=(".git",))
_lbc_tree_digest(_lbc_h, ROOT / "patches/libpthread", skip_dirs=(".git",))
for _lbc_root in (ROOT / ".cache/fakeroot/System/Library/Frameworks/Kernel.framework/Versions/A/Headers",
                  ROOT / ".cache/fakeroot/System/Library/Frameworks/Kernel.framework/Versions/A/PrivateHeaders"):
    _lbc_tree_digest(_lbc_h, _lbc_root, skip_dirs=(".git",), suffixes=(".h",))
for _lbc_p in (_lbc_Path(__file__), ROOT / "scripts/kernel_target.py", ROOT / "scripts/xnu_symbols.py",
               ROOT / ".cache/xnu-work/bsd/kern/source_pthread_bootstrap.c",
               ROOT / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/prng_random.o.json",
               ROOT / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/link.filelist",
               ROOT / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/all-alias.exp"):
    if _lbc_p.is_file():
        _lbc_file_digest(_lbc_h, _lbc_p)
_lbc_env_digest(_lbc_h)
_lbc_h.update(b"\\0".join(x.encode() for x in _lbc_sys.argv[1:]))
_lbc_key = _lbc_h.hexdigest()
_lbc_stamp = OUT / ".local-cache.sha256"
_lbc_outputs = [OUT / "libpthread_kernel.a", OUT / "report.json", OUT / "kern_init.o",
                OUT / "kern_support.o", OUT / "kern_synch.o", OUT / "source_pthread_bootstrap.o"]
if _lbc_stamp.is_file() and _lbc_stamp.read_text().strip() == _lbc_key and all(_lbc_p.is_file() for _lbc_p in _lbc_outputs):
    print("libpthread: reused cached objects", flush=True)
    raise SystemExit(0)
"""
    text = text.replace(out_anchor, out_anchor + block, 1)
    text += "\n_lbc_stamp.write_text(_lbc_key + '\\n')\n"
    path.write_text(text)
    return True


def _patch_ath12k(path: Path) -> bool:
    text = path.read_text()
    if CACHE_HEADER_MARKER in text:
        return False
    import_anchor = "from kernel_target import TRIPLE\n"
    if text.count(import_anchor) != 1:
        raise SystemExit(f"{path}: import anchor missing")
    text = text.replace(import_anchor, import_anchor + "\n" + CACHE_HELPERS + "\n", 1)
    old_unlink = "(out / 'build-report.json').unlink(missing_ok=True)\n"
    if text.count(old_unlink) != 1:
        raise SystemExit(f"{path}: report unlink anchor missing")
    text = text.replace(old_unlink, "", 1)
    build_anchor = "def build(job):\n"
    if text.count(build_anchor) != 1:
        raise SystemExit(f"{path}: build(job) anchor missing")
    block = """# [local-build-cache] ath12k script cache
def _local_ath12k_key():
    h = _lbc_hashlib.sha256()
    h.update(b"ath12k-v1\\n")
    for p in (_lbc_Path(__file__), module / "tools/sources.txt", module / "tools/fetch-sources.sh", module / "tools/prepare.sh"):
        if p.is_file():
            _lbc_file_digest(h, p)
    h.update(str(module).encode())
    h.update(b"\\0")
    h.update(str(out).encode())
    h.update(b"\\0")
    h.update("\\0".join(_lbc_sys.argv[1:]).encode())
    return h.hexdigest()


def _local_ath12k_cached():
    stamp = out / ".local-cache.sha256"
    if not stamp.is_file() or stamp.read_text().strip() != _local_ath12k_key():
        return False
    if not all(obj.is_file() for _, obj, _ in jobs):
        return False
    if not (out / "build-report.json").is_file() or not (out / "rename.txt").is_file():
        return False
    for src, obj, extra in jobs:
        raw_obj = raw / obj.name
        identity = raw_obj.with_suffix(".inputs.json")
        dependencies = raw_obj.with_suffix(".d")
        if not raw_obj.is_file() or not identity.is_file():
            return False
        try:
            record = json.loads(identity.read_text())
        except (OSError, ValueError):
            return False
        command = [clang, "-c", *extra, *flags, "-MD", "-MF", str(dependencies), str(src), "-o", str(raw_obj)]
        if record.get("schema") != 1 or record.get("command") != command:
            return False
        if record.get("object_sha256") != hashlib.sha256(raw_obj.read_bytes()).hexdigest():
            return False
        deps = record.get("dependencies", {})
        if not deps:
            return False
        for path, digest in deps.items():
            try:
                if hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest:
                    return False
            except OSError:
                return False
    return True


if _local_ath12k_cached():
    print("ath12k: reused cached objects", flush=True)
    for _, obj, _ in jobs:
        print(f"OBJ {obj}")
    raise SystemExit(0)
(out / "build-report.json").unlink(missing_ok=True)

"""
    text = text.replace(build_anchor, block + build_anchor, 1)
    text += "\n(out / '.local-cache.sha256').write_text(_local_ath12k_key() + '\\n')\n"
    path.write_text(text)
    return True


def _patch_adreno_kits(path: Path) -> bool:
    text = path.read_text()
    if CACHE_HEADER_MARKER in text:
        return False
    import_anchor = "from kernel_target import TRIPLE\n"
    if text.count(import_anchor) != 1:
        raise SystemExit(f"{path}: import anchor missing")
    text = text.replace(import_anchor, import_anchor + "\n" + CACHE_HELPERS + "\n", 1)
    loop_anchor = "for source in sources:\n    recipe = c_recipe if source.suffix == '.c' else cxx_recipe\n"
    if text.count(loop_anchor) != 1:
        raise SystemExit(f"{path}: source loop anchor missing")
    block = """# [local-build-cache] adreno740 kits script cache
_lbc_h = _lbc_hashlib.sha256()
_lbc_h.update(b"adreno740-kits-v1\\n")
for _lbc_root in (ROOT / "kits/Sm8550Platform", ROOT / "kits/AdrenoFirmware",
                  ROOT / "kits/ArmSmmu4K", ROOT / "kits/AdrenoPM4", ROOT / "drivers/Adreno740",
                  ROOT / "build/sheng-gmu", ROOT / "build/sheng-gpu-smmu",
                  ROOT / "build/adreno740/include", ROOT / ".cache/firmware/sheng-gpu"):
    _lbc_tree_digest(_lbc_h, _lbc_root, suffixes=(".c", ".cpp", ".h", ".hpp", ".hh", ".inc", ".bin", ".mbn", ".fw"))
_lbc_tree_digest(_lbc_h, ROOT / "kits/sheng", suffixes=(".h", ".hpp", ".hh", ".inc"))
_lbc_tree_digest(_lbc_h, ROOT / ".cache/xnu-work/osfmk", suffixes=(".h", ".hpp", ".hh", ".inc"))
for _lbc_p in (_lbc_Path(__file__), ROOT / "kits/sheng/ShengGmuVotes.c",
               (ROOT / "drivers/Adreno740").resolve().parent / "AdrenoMetal/OriginalAcceleratorABI.h",
               ROOT / "scripts/kernel_target.py", ROOT / "scripts/data/adreno-inputs.json",
               ROOT / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT/bsd_init.o.json",
               ROOT / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json"):
    if _lbc_p.is_file():
        _lbc_file_digest(_lbc_h, _lbc_p)
_lbc_env_digest(_lbc_h)
_lbc_h.update(b"\\0".join(x.encode() for x in _lbc_sys.argv[1:]))
_lbc_key = _lbc_h.hexdigest()
_lbc_stamp = out / ".local-cache.sha256"
_lbc_objects = [out / (source.stem + (".kit.o" if source.suffix == ".c" else ".o")) for source in sources]
_lbc_objects += [out / "firmware.o", out / "libAdreno740.a", out / "gpu-trace-build.json"]
if _lbc_stamp.is_file() and _lbc_stamp.read_text().strip() == _lbc_key and all(_lbc_p.is_file() for _lbc_p in _lbc_objects):
    print("PASS: adreno740 kits reused from cache")
    raise SystemExit(0)

"""
    text = text.replace(loop_anchor, block + loop_anchor, 1)
    text += "\n_lbc_stamp.write_text(_lbc_key + '\\n')\n"
    path.write_text(text)
    return True


def _patch_adreno_accelerator(path: Path) -> bool:
    text = path.read_text()
    if CACHE_HEADER_MARKER in text:
        return False
    import_anchor = "from kernel_target import ARCH, IOS_VERSION, TRIPLE\n"
    if text.count(import_anchor) != 1:
        raise SystemExit(f"{path}: import anchor missing")
    text = text.replace(import_anchor, import_anchor + "\n" + CACHE_HELPERS + "\n", 1)
    obj_anchor = "obj = OUT / 'NativeAdrenoAccelerator.o'\n"
    if text.count(obj_anchor) != 1:
        raise SystemExit(f"{path}: obj anchor missing")
    block = """# [local-build-cache] adreno740 accelerator script cache
def _local_accel_key():
    h = _lbc_hashlib.sha256()
    h.update(b"adreno740-accelerator-v1\\n")
    for p in (_lbc_Path(__file__), source, source.resolve().parent.parent / "AdrenoMetal/OriginalAcceleratorABI.h",
              plan_path, ROOT / "scripts/kernel_target.py",
              ROOT / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json"):
        if _lbc_Path(p).is_file():
            _lbc_file_digest(h, _lbc_Path(p))
    _lbc_env_digest(h)
    h.update(f"{FILESET}:{BUILD}:{BASE}:{SERVICE_ENTRIES}".encode())
    return h.hexdigest()


def _local_accel_archive_sha():
    native = ROOT / "build/adreno740/libAdreno740.a"
    return _lbc_hashlib.sha256(native.read_bytes()).hexdigest() if native.is_file() else None


_local_accel_stamp = OUT / ".local-cache.json"
_local_accel_key = _local_accel_key()
_local_accel_outputs = [obj, OUT / "NativeAdrenoAccelerator.late.o", OUT / "original-bindings.S",
                        OUT / "original-bindings.o", OUT / "libAdreno740Accelerator.late.a",
                        OUT / "build-report.json"]
if FILESET:
    _local_accel_outputs += [OUT / "original-addresses.S", OUT / "original-addresses.o"]
if _local_accel_stamp.is_file():
    try:
        _local_accel_rec = json.loads(_local_accel_stamp.read_text())
    except ValueError:
        _local_accel_rec = {}
    if (_local_accel_rec.get("key") == _local_accel_key and
            _local_accel_rec.get("archive") == _local_accel_archive_sha() and
            all(_lbc_p.is_file() for _lbc_p in _local_accel_outputs)):
        print("PASS: staged AGXAccelerator reused from cache")
        raise SystemExit(0)

"""
    text = text.replace(obj_anchor, obj_anchor + block, 1)
    text += "\n_local_accel_stamp.write_text(json.dumps({'key': _local_accel_key, 'archive': _local_accel_archive_sha()}, sort_keys=True) + '\\n')\n"
    path.write_text(text)
    return True


def _patch_source_drivers(path: Path) -> bool:
    text = path.read_text()
    if CACHE_HEADER_MARKER in text:
        return False
    root_anchor = "ROOT = Path(__file__).resolve().parents[1]\n"
    if text.count(root_anchor) != 1:
        raise SystemExit(f"{path}: ROOT anchor missing")
    text = text.replace(root_anchor, root_anchor + "\n" + CACHE_HELPERS + "\n", 1)
    old_loop = """        for source, flags in sources:
            output = out / (source.stem + '.o')
            output.unlink(missing_ok=True)
            source_record = c_record if source.suffix == '.c' else record
            command = compile_command(source_record, source, output, includes, extra + flags)
            (out / (source.stem + '.command.json')).write_text(json.dumps(command, indent=2) + '\\n')
            result = subprocess.run(command, cwd=source_record['directory'], text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            (out / (source.stem + '.log')).write_text(result.stdout)
            if result.returncode:
                raise SystemExit(f'{source.name}: compile failed\\n{result.stdout[-5000:]}')
            target.check_object(output.read_bytes(), source.name)
            dependencies = {}
            deptext = output.with_suffix('.d').read_text().replace('\\\\\\n', '')
            for name in shlex.split(deptext.split(':', 1)[1]):
                path = Path(name)
                if not path.is_absolute():
                    path = Path(source_record['directory']) / path
                dependencies[str(path.resolve())] = sha(path)
            (out / (source.stem + '.inputs.json')).write_text(json.dumps(dependencies, indent=2) + '\\n')
            imports = nm(output, '-u')
            details.append(dict(source=str(source), source_sha256=sha(source), object=str(output),
                                object_sha256=sha(output), undefined_symbols=sorted(imports),
                                warnings=sum('warning:' in line for line in result.stdout.splitlines())))
            objects.append(output)
"""
    new_loop = """        for source, flags in sources:
            output = out / (source.stem + '.o')
            source_record = c_record if source.suffix == '.c' else record
            command = compile_command(source_record, source, output, includes, extra + flags)
            _lbc_cached = _local_compile_skip(command, source, output, source_record['directory'])
            if not _lbc_cached:
                output.unlink(missing_ok=True)
                (out / (source.stem + '.command.json')).write_text(json.dumps(command, indent=2) + '\\n')
                result = subprocess.run(command, cwd=source_record['directory'], text=True,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                (out / (source.stem + '.log')).write_text(result.stdout)
                if result.returncode:
                    raise SystemExit(f'{source.name}: compile failed\\n{result.stdout[-5000:]}')
                _local_compile_save(command, source, output, source_record['directory'])
            target.check_object(output.read_bytes(), source.name)
            dependencies = {}
            deptext = output.with_suffix('.d').read_text().replace('\\\\\\n', '')
            for name in shlex.split(deptext.split(':', 1)[1]):
                path = Path(name)
                if not path.is_absolute():
                    path = Path(source_record['directory']) / path
                dependencies[str(path.resolve())] = sha(path)
            (out / (source.stem + '.inputs.json')).write_text(json.dumps(dependencies, indent=2) + '\\n')
            imports = nm(output, '-u')
            _lbc_stdout = (out / (source.stem + '.log')).read_text() if _lbc_cached else result.stdout
            details.append(dict(source=str(source), source_sha256=sha(source), object=str(output),
                                object_sha256=sha(output), undefined_symbols=sorted(imports),
                                warnings=sum('warning:' in line for line in _lbc_stdout.splitlines())))
            objects.append(output)
"""
    if text.count(old_loop) != 1:
        raise SystemExit(f"{path}: compile loop anchor missing")
    text = text.replace(old_loop, new_loop, 1)
    old_ar = "        subprocess.run(['xcrun', 'ar', 'rcs', str(archive), *map(str, objects)], check=True)\n"
    new_ar = """        _ar_cmd = ['xcrun', 'ar', 'rcs', str(archive), *map(str, objects)]
        if not _local_tool_skip(_ar_cmd, [str(o) for o in objects], archive):
            subprocess.run(_ar_cmd, check=True)
            _local_tool_save(_ar_cmd, [str(o) for o in objects], archive)
"""
    if text.count(old_ar) != 1:
        raise SystemExit(f"{path}: ar anchor missing")
    text = text.replace(old_ar, new_ar, 1)
    old_link = """    partial = out / 'source-drivers.partial.o'
    partial.unlink(missing_ok=True)
    link = ['xcrun', 'ld', '-r', '-arch', target.ARCH, '-platform_version', 'ios',
            target.IOS_VERSION, target.IOS_VERSION, '-o', str(partial), '-all_load',
            *[entry['archive'] for entry in entries.values()]]
    (out / 'partial-link-command.json').write_text(json.dumps(link, indent=2) + '\\n')
    result = subprocess.run(link, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    (out / 'partial-link.log').write_text(result.stdout)
    if result.returncode:
        raise SystemExit(f'Relocatable link failed:\\n{result.stdout}')
    target.check_object(partial.read_bytes(), 'Combined source drivers')
"""
    new_link = """    partial = out / 'source-drivers.partial.o'
    link = ['xcrun', 'ld', '-r', '-arch', target.ARCH, '-platform_version', 'ios',
            target.IOS_VERSION, target.IOS_VERSION, '-o', str(partial), '-all_load',
            *[entry['archive'] for entry in entries.values()]]
    _ld_inputs = [entry['archive'] for entry in entries.values()]
    if not _local_tool_skip(link, _ld_inputs, partial):
        partial.unlink(missing_ok=True)
        (out / 'partial-link-command.json').write_text(json.dumps(link, indent=2) + '\\n')
        result = subprocess.run(link, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        (out / 'partial-link.log').write_text(result.stdout)
        if result.returncode:
            raise SystemExit(f'Relocatable link failed:\\n{result.stdout}')
        _local_tool_save(link, _ld_inputs, partial)
    target.check_object(partial.read_bytes(), 'Combined source drivers')
"""
    if text.count(old_link) != 1:
        raise SystemExit(f"{path}: partial link anchor missing")
    text = text.replace(old_link, new_link, 1)
    path.write_text(text)
    return True


def _patch_source_storage(path: Path) -> bool:
    text = path.read_text()
    if CACHE_HEADER_MARKER in text:
        return False
    root_anchor = "ROOT = Path(__file__).resolve().parents[1]\n"
    if text.count(root_anchor) != 1:
        raise SystemExit(f"{path}: ROOT anchor missing")
    text = text.replace(root_anchor, root_anchor + "\n" + CACHE_HELPERS + "\n", 1)
    old_loop = """    for source in sources:
        record = (bsd if source.name in bsd_sources else c) if source.suffix == '.c' else cpp
        output = out / (source.stem + '.o')
        command = build.compile_command(record, source, output, includes, flags)
        if source == base:
            command.append('-Wno-error')
        result = subprocess.run(command, cwd=record['directory'], text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        (out / (source.stem + '.command.json')).write_text(json.dumps(command, indent=2) + '\\n')
        (out / (source.stem + '.log')).write_text(result.stdout)
        if result.returncode:
            raise SystemExit(result.stdout[-6000:])
        target.check_object(output.read_bytes(), source.name)
        if source.name in ('IOBlockStorageDevice.cpp', 'NativeUfs.cpp', 'NativeRamBlock.cpp'):
            late = output.with_suffix('.late.o')
            subprocess.run([objcopy, '--remove-section=__DATA,__mod_init_func',
                            f'--globalize-symbol=__GLOBAL__sub_I_{source.name}', output, late], check=True)
            output = late
        objects.append(output)
        inputs[str(source)] = build.sha(source)
"""
    new_loop = """    for source in sources:
        record = (bsd if source.name in bsd_sources else c) if source.suffix == '.c' else cpp
        output = out / (source.stem + '.o')
        command = build.compile_command(record, source, output, includes, flags)
        if source == base:
            command.append('-Wno-error')
        _lbc_cached = _local_compile_skip(command, source, output, record['directory'])
        if not _lbc_cached:
            output.unlink(missing_ok=True)
            (out / (source.stem + '.command.json')).write_text(json.dumps(command, indent=2) + '\\n')
            result = subprocess.run(command, cwd=record['directory'], text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            (out / (source.stem + '.log')).write_text(result.stdout)
            if result.returncode:
                raise SystemExit(result.stdout[-6000:])
            _local_compile_save(command, source, output, record['directory'])
        target.check_object(output.read_bytes(), source.name)
        if source.name in ('IOBlockStorageDevice.cpp', 'NativeUfs.cpp', 'NativeRamBlock.cpp'):
            late = output.with_suffix('.late.o')
            late_cmd = [objcopy, '--remove-section=__DATA,__mod_init_func',
                        f'--globalize-symbol=__GLOBAL__sub_I_{source.name}', output, late]
            if not _local_tool_skip(late_cmd, [output], late):
                subprocess.run(late_cmd, check=True)
                _local_tool_save(late_cmd, [output], late)
            output = late
        objects.append(output)
        inputs[str(source)] = build.sha(source)
"""
    if text.count(old_loop) != 1:
        raise SystemExit(f"{path}: compile loop anchor missing")
    text = text.replace(old_loop, new_loop, 1)
    old_ar = """    archive = out / 'libShengSourceStorage.a'
    archive.unlink(missing_ok=True)
    subprocess.run(['xcrun', 'ar', 'rcs', archive, *objects], check=True)
    # Keep the catalog's archive output stable for the resolved-tree copier.
    catalog_output = tree / 'build/sheng-ufs/libShengUfs.a'
    catalog_output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(archive, catalog_output)
"""
    new_ar = """    archive = out / 'libShengSourceStorage.a'
    _ar_cmd = ['xcrun', 'ar', 'rcs', archive, *objects]
    if not _local_tool_skip(_ar_cmd, [str(o) for o in objects], archive):
        archive.unlink(missing_ok=True)
        subprocess.run(_ar_cmd, check=True)
        _local_tool_save(_ar_cmd, [str(o) for o in objects], archive)
    # Keep the catalog's archive output stable for the resolved-tree copier.
    catalog_output = tree / 'build/sheng-ufs/libShengUfs.a'
    catalog_output.parent.mkdir(parents=True, exist_ok=True)
    if not catalog_output.is_file() or catalog_output.read_bytes() != archive.read_bytes():
        shutil.copyfile(archive, catalog_output)
"""
    if text.count(old_ar) != 1:
        raise SystemExit(f"{path}: archive anchor missing")
    text = text.replace(old_ar, new_ar, 1)
    path.write_text(text)
    return True


def _patch_uvc(path: Path) -> bool:
    text = path.read_text()
    if CACHE_HEADER_MARKER in text:
        return False
    import_anchor = "from pathlib import Path\n"
    if text.count(import_anchor) != 1:
        raise SystemExit(f"{path}: import anchor missing")
    text = text.replace(import_anchor, import_anchor + "\n" + CACHE_HELPERS + "\n", 1)
    out_anchor = """    out = tree / "build/sheng-uvc"
    out.mkdir(parents=True, exist_ok=True)
    emit_uvc_abi_header(fixture, out / "OriginalUsbUvcABI.h")
"""
    if text.count(out_anchor) != 1:
        raise SystemExit(f"{path}: out anchor missing")
    block = """    out = tree / "build/sheng-uvc"
    out.mkdir(parents=True, exist_ok=True)
    _uvc_outputs = [out / "ShengVirtualUvc.late.o", out / "uvc-bindings.o", out / "uvc-addresses.o"]
    _uvc_stamp = out / ".local-cache.sha256"
    _uvc_h = _lbc_hashlib.sha256()
    _uvc_h.update(b"uvc-v1\\n")
    for _uvc_p in (_lbc_Path(__file__), device / "scripts/usb-uvc-26C5035r.json",
                   device / "package/ShengVirtualUvc.cpp"):
        if _uvc_p.is_file():
            _lbc_file_digest(_uvc_h, _uvc_p)
    for _uvc_root in (device / "package", cam_dir / "kernel", cam_dir / "include"):
        _lbc_tree_digest(_uvc_h, _uvc_root, suffixes=(".h", ".hpp", ".hh", ".inc"))
    _uvc_h.update(f"{device}:{tree}:{cam_dir}:{triple}:{slide}:{abi_sha256}".encode())
    _uvc_key = _uvc_h.hexdigest()
    if _uvc_stamp.is_file() and _uvc_stamp.read_text().strip() == _uvc_key and all(p.is_file() for p in _uvc_outputs):
        return _uvc_outputs
    emit_uvc_abi_header(fixture, out / "OriginalUsbUvcABI.h")
"""
    text = text.replace(out_anchor, block, 1)
    old_ret = """    print(f"Virtual UVC: verified {len(fixture['controller']['slots'])} HC + {len(fixture['port']['slots'])} Port PAC vtable slots")
    return [late_obj, out / "uvc-bindings.o", out / "uvc-addresses.o"]
"""
    new_ret = """    print(f"Virtual UVC: verified {len(fixture['controller']['slots'])} HC + {len(fixture['port']['slots'])} Port PAC vtable slots")
    _uvc_stamp.write_text(_uvc_key + "\\n")
    return [late_obj, out / "uvc-bindings.o", out / "uvc-addresses.o"]
"""
    if text.count(old_ret) != 1:
        raise SystemExit(f"{path}: return anchor missing")
    text = text.replace(old_ret, new_ret, 1)
    path.write_text(text)
    return True


def _patch_component_script(path: Path, name: str, key_roots: str, key_files: str) -> bool:
    text = path.read_text()
    if CACHE_HEADER_MARKER in text:
        return False
    import_anchor = "from pathlib import Path\n"
    if text.count(import_anchor) != 1:
        raise SystemExit(f"{path}: import anchor missing")
    text = text.replace(import_anchor, import_anchor + "\n" + CACHE_HELPERS + "\n", 1)
    anchor = "for source in sources:\n"
    if text.count(anchor) != 1:
        raise SystemExit(f"{path}: source loop anchor missing")
    block = f"""# [local-build-cache] {name} script cache
_lbc_h = _lbc_hashlib.sha256()
_lbc_h.update(b"{name}-v1\\n")
{key_roots}
{key_files}
_lbc_env_digest(_lbc_h)
_lbc_h.update(b"\\0".join(x.encode() for x in _lbc_sys.argv[1:]))
_lbc_key = _lbc_h.hexdigest()
_lbc_stamp = out / ".local-cache.sha256"
_lbc_objects = [out / (source.stem + ".o") for source in sources]
if (_lbc_stamp.is_file() and _lbc_stamp.read_text().strip() == _lbc_key and
        (out / "report.json").is_file() and all(p.is_file() for p in _lbc_objects)):
    print("{name}: reused cached objects", flush=True)
    for obj in _lbc_objects:
        print("OBJ " + str(obj))
    raise SystemExit(0)
"""
    text = text.replace(anchor, block + anchor, 1)
    text = text.replace(anchor, anchor, 1)
    text += "\n(out / '.local-cache.sha256').write_text(_lbc_key + '\\n')\n"
    path.write_text(text)
    return True


def _patch_qca_bluetooth(path: Path) -> bool:
    return _patch_component_script(
        path, "qca-bluetooth",
        '_lbc_tree_digest(_lbc_h, component, skip_dirs=(".git", "build", "target", "__pycache__"), suffixes=(".c", ".h", ".hpp", ".inc", ".py", ".json", ".txt", ".sh"))\n'
        '_lbc_tree_digest(_lbc_h, soc, suffixes=(".c", ".h", ".hpp", ".inc"))\n'
        '_lbc_tree_digest(_lbc_h, tree / "kits/ArmSmmu4K", suffixes=(".h", ".hpp", ".inc"))',
        'for _lbc_p in (_lbc_Path(__file__), record, bsd):\n'
        '    if _lbc_p.is_file():\n'
        '        _lbc_file_digest(_lbc_h, _lbc_p)',
    )


def _patch_qcom_iris(path: Path) -> bool:
    return _patch_component_script(
        path, "qcom-iris",
        '_lbc_tree_digest(_lbc_h, component, skip_dirs=(".git", "build", "target", "__pycache__"), suffixes=(".c", ".h", ".hpp", ".inc", ".py", ".json", ".txt", ".sh"))\n'
        '_lbc_tree_digest(_lbc_h, tree / "kits/ArmSmmu4K", suffixes=(".h", ".hpp", ".inc"))\n'
        '_lbc_tree_digest(_lbc_h, tree / ".cache/xnu-work/osfmk", suffixes=(".h", ".hpp", ".hh", ".inc"))',
        'for _lbc_p in (_lbc_Path(__file__), tree / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json"):\n'
        '    if _lbc_p.is_file():\n'
        '        _lbc_file_digest(_lbc_h, _lbc_p)',
    )


def _patch_qcom_camera(path: Path) -> bool:
    return _patch_component_script(
        path, "qcom-camera",
        '_lbc_tree_digest(_lbc_h, component, skip_dirs=(".git", "build", "target", "__pycache__"), suffixes=(".c", ".h", ".hpp", ".inc", ".py", ".json", ".txt", ".sh"))\n'
        '_lbc_tree_digest(_lbc_h, tree / ".cache/xnu-work/osfmk", suffixes=(".h", ".hpp", ".hh", ".inc"))',
        'for _lbc_p in (_lbc_Path(__file__), tree / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json"):\n'
        '    if _lbc_p.is_file():\n'
        '        _lbc_file_digest(_lbc_h, _lbc_p)',
    )


def patch_scripts(work: Path, tree: Path | None) -> None:
    patchers = {
        "build-gop-legacy-display-27.py": _patch_gop_script,
        "build-arm-driver.py": _patch_arm_script,
        "build-corecrypto-14.py": _patch_corecrypto,
        "build-libpthread-kernel.py": _patch_libpthread,
        "build-ath12k-wifi.py": _patch_ath12k,
        "build-adreno740-kits.py": _patch_adreno_kits,
        "build-adreno740-accelerator.py": _patch_adreno_accelerator,
        "build-sheng-source-drivers.py": _patch_source_drivers,
        "build-sheng-source-storage.py": _patch_source_storage,
        "build-sheng-uvc.py": _patch_uvc,
        "build-qca-bluetooth.py": _patch_qca_bluetooth,
        "build-qcom-iris.py": _patch_qcom_iris,
        "build-qcom-camera.py": _patch_qcom_camera,
    }
    work_dirs = [work / "UniXNU-sheng/scripts", work / "UniXNU/scripts"]
    for name, patcher in patchers.items():
        primary = next((d / name for d in work_dirs if (d / name).is_file()), None)
        if primary is None:
            # Scripts only present in a prepared tree still get patched in place.
            candidates = [tree / "scripts" / name] if tree is not None and (tree / "scripts" / name).is_file() else []
        else:
            patched_primary = patcher(primary)
            if patched_primary:
                print(f"[local-build-cache] patched {primary}")
            candidates = [d / name for d in work_dirs if d / name != primary and (d / name).is_file()]
            if tree is not None and (tree / "scripts" / name).is_file():
                tree_script = tree / "scripts" / name
                tree_script.write_text(primary.read_text())
                candidates = [p for p in candidates if p != tree_script]
        for path in candidates:
            if patcher(path):
                print(f"[local-build-cache] patched {path}")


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
