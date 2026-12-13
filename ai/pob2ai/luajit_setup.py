"""Prepare a LuaJIT executable that runs on PoB's own LuaJIT library (Windows).

PoB's code uses compound assignment (`x += 1`), which stock LuaJIT releases do not
parse, while the `lua51.dll` shipped in PoB's runtime/ does. A stock `luajit.exe`
front end links against `lua51.dll` and refuses to load a library with a different
build number only because of one versioned import symbol
(`luaJIT_version_2_1_<build>`). We copy the front end next to PoB's DLL and rewrite
that symbol name to match. The public Lua C API it uses is stable across 2.1 builds.

The clean alternative is building LuaJIT from source at the commit used by PoB's CI
(see the repository Dockerfile).
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

from .paths import IS_WINDOWS, PobPathError, local_luajit_dir, runtime_dir

VERSION_SYMBOL = re.compile(rb"luaJIT_version_2_1_\d+")
RUNTIME_DLLS = ["lua51.dll", "vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll"]


def _source_luajit() -> Path:
    env = os.environ.get("POB2AI_LUAJIT_SOURCE")
    candidates = [Path(env)] if env else []
    on_path = shutil.which("luajit")
    if on_path:
        candidates.append(Path(on_path))
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "Programs" / "LuaJIT" / "bin" / "luajit.exe")
    for path in candidates:
        if path.is_file() and path.resolve().parent != local_luajit_dir().resolve():
            return path
    raise PobPathError(
        "stock luajit.exe not found; install it with `winget install DEVCOM.LuaJIT` "
        "or set POB2AI_LUAJIT_SOURCE"
    )


def _symbol(data: bytes, what: str) -> bytes:
    found = set(VERSION_SYMBOL.findall(data))
    if len(found) != 1:
        raise PobPathError(f"expected one LuaJIT version symbol in {what}, found {sorted(found)}")
    return found.pop()


def _sha1(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()


def check_luajit(exe: Path) -> bool:
    """True if `exe` parses PoB-style compound assignment."""
    try:
        out = subprocess.run(
            [str(exe), "-e", "local x = 1; x += 1; io.write(x)"],
            capture_output=True, timeout=30,
        )
    except OSError:
        return False
    return out.returncode == 0 and out.stdout.strip() == b"2"


def setup_luajit(force: bool = False) -> Path:
    """Create (or refresh) the repo-local luajit/ folder. Returns the executable path."""
    if not IS_WINDOWS:
        raise PobPathError("setup is only needed on Windows; on Linux use a LuaJIT built from the Dockerfile commit")
    target_dir = local_luajit_dir()
    target_exe = target_dir / "luajit.exe"
    runtime = runtime_dir()

    up_to_date = target_exe.is_file() and all(
        (target_dir / name).is_file() and _sha1(target_dir / name) == _sha1(runtime / name)
        for name in RUNTIME_DLLS
    )
    if up_to_date and not force and check_luajit(target_exe):
        return target_exe

    wanted = _symbol((runtime / "lua51.dll").read_bytes(), "runtime/lua51.dll")
    source = _source_luajit()
    exe_bytes = source.read_bytes()
    current = _symbol(exe_bytes, str(source))
    if len(current) != len(wanted):
        raise PobPathError(
            f"cannot patch {source}: symbol {current!r} and {wanted!r} differ in length; "
            "build LuaJIT from source instead"
        )

    target_dir.mkdir(exist_ok=True)
    for name in RUNTIME_DLLS:
        shutil.copy2(runtime / name, target_dir / name)
    target_exe.write_bytes(exe_bytes.replace(current, wanted))

    if not check_luajit(target_exe):
        raise PobPathError(f"{target_exe} was created but does not run PoB-style Lua")
    return target_exe
