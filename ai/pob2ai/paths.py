"""Locating the PoB checkout, its runtime and a compatible LuaJIT."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
SERVER_LUA = PACKAGE_DIR / "lua" / "server.lua"
IS_WINDOWS = sys.platform == "win32"


class PobPathError(RuntimeError):
    pass


def repo_root() -> Path:
    """Root of the PoB checkout (the folder that contains src/HeadlessWrapper.lua).

    Override with the POB2AI_REPO environment variable.
    """
    env = os.environ.get("POB2AI_REPO")
    if env:
        root = Path(env).resolve()
        if not (root / "src" / "HeadlessWrapper.lua").is_file():
            raise PobPathError(f"POB2AI_REPO={env} does not contain src/HeadlessWrapper.lua")
        return root
    for candidate in [PACKAGE_DIR, *PACKAGE_DIR.parents]:
        if (candidate / "src" / "HeadlessWrapper.lua").is_file():
            return candidate
    raise PobPathError("could not find the PoB checkout; set POB2AI_REPO")


def src_dir() -> Path:
    return repo_root() / "src"


def runtime_dir() -> Path:
    return repo_root() / "runtime"


def local_luajit_dir() -> Path:
    """Repo-local LuaJIT folder (git-ignored), prepared by `pob2ai setup`."""
    return repo_root() / "luajit"


def gui_bridge_info_file() -> Path:
    """Port/token file written by the bridge inside a running PoB window (POB2AI_GUI_INFO overrides)."""
    env = os.environ.get("POB2AI_GUI_INFO")
    return Path(env) if env else repo_root() / "ai" / ".gui_bridge.json"


def find_luajit() -> Path:
    """LuaJIT executable that runs PoB code.

    Order: POB2AI_LUAJIT env var, repo-local luajit/ folder, `luajit` on PATH.
    PoB uses compound assignment (`x += 1`), so a stock LuaJIT build may not work;
    on Windows run `python -m pob2ai setup` to create the repo-local one.
    """
    env = os.environ.get("POB2AI_LUAJIT")
    if env:
        path = Path(env)
        if not path.is_file():
            raise PobPathError(f"POB2AI_LUAJIT={env} does not exist")
        return path
    local = local_luajit_dir() / ("luajit.exe" if IS_WINDOWS else "luajit")
    if local.is_file():
        return local
    on_path = shutil.which("luajit")
    if on_path and not IS_WINDOWS:
        return Path(on_path)
    raise PobPathError(
        "no PoB-compatible LuaJIT found; run `python -m pob2ai setup` "
        "(Windows) or set POB2AI_LUAJIT"
    )


def engine_env() -> dict[str, str]:
    """Environment for running PoB headless (cwd must be src/)."""
    env = dict(os.environ)
    env["LUA_PATH"] = "../runtime/lua/?.lua;../runtime/lua/?/init.lua;;"
    if IS_WINDOWS:
        env["LUA_CPATH"] = "../runtime/?.dll;;"
    return env
