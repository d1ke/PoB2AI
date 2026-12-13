"""Client for the long-running PoB engine process (pob2ai/lua/server.lua).

The engine loads Path of Building once (~2 s) and keeps one build in memory, so
repeated calculations ("what if I equip this?") cost milliseconds, not seconds.

    with PobEngine() as pob:
        pob.load_build(code="eNrtW...")
        print(pob.stats(["CombinedDPS", "Life"]))
        print(pob.what_if([{"label": "ring", "item": {"raw": ring_text}}]))
"""

from __future__ import annotations

import collections
import itertools
import json
import queue
import subprocess
import threading
from pathlib import Path
from typing import Any, Iterable

from . import paths
from .buildcode import decode_build_code, encode_build_code, looks_like_xml


class PobEngineError(RuntimeError):
    """The engine returned an error for a request (the process keeps running)."""

    def __init__(self, message: str, traceback: str | None = None):
        super().__init__(message)
        self.traceback = traceback


class PobEngineDied(RuntimeError):
    """The engine process exited or stopped responding."""


class PobEngine:
    def __init__(
        self,
        luajit: str | Path | None = None,
        startup_timeout: float = 120.0,
        call_timeout: float = 300.0,
    ):
        self._luajit = Path(luajit) if luajit else paths.find_luajit()
        self._startup_timeout = startup_timeout
        self._call_timeout = call_timeout
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._responses: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._stderr_tail: collections.deque[str] = collections.deque(maxlen=200)
        self._proc: subprocess.Popen[bytes] | None = None
        self.info: dict[str, Any] = {}

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> "PobEngine":
        if self._proc is not None:
            return self
        self._proc = subprocess.Popen(
            [str(self._luajit), str(paths.SERVER_LUA)],
            cwd=paths.src_dir(),
            env=paths.engine_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        ready = self._wait_response(0, self._startup_timeout)
        if "error" in ready:
            self.close()
            raise PobEngineDied(f"{ready['error'].get('message')}\n{self.stderr_tail()}")
        self.info = ready["result"]["info"]
        return self

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        if proc.poll() is None:
            try:
                msg = json.dumps({"id": next(self._ids), "method": "shutdown"}) + "\n"
                proc.stdin.write(msg.encode("utf-8"))
                proc.stdin.flush()
                proc.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
                proc.wait()
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass

    def __enter__(self) -> "PobEngine":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stderr_tail(self, lines: int = 30) -> str:
        return "\n".join(list(self._stderr_tail)[-lines:])

    # -- protocol ----------------------------------------------------------

    def _read_stdout(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("{"):
                self._stderr_tail.append(f"[stdout] {line}")
                continue
            try:
                self._responses.put(json.loads(line))
            except json.JSONDecodeError:
                self._stderr_tail.append(f"[stdout] {line}")
        self._responses.put(None)  # EOF marker

    def _read_stderr(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stderr is not None
        for raw in proc.stderr:
            self._stderr_tail.append(raw.decode("utf-8", errors="replace").rstrip())

    def _wait_response(self, req_id: int, timeout: float) -> dict[str, Any]:
        while True:
            try:
                msg = self._responses.get(timeout=timeout)
            except queue.Empty:
                raise PobEngineDied(f"no response from PoB engine within {timeout}s\n{self.stderr_tail()}")
            if msg is None:
                raise PobEngineDied(f"PoB engine exited\n{self.stderr_tail()}")
            if msg.get("id") == req_id:
                return msg
            if msg.get("id") is None and "error" in msg:
                raise PobEngineError(msg["error"].get("message", "protocol error"))

    def call(self, method: str, timeout: float | None = None, **params: Any) -> Any:
        """Send one request and return its result (raises PobEngineError on engine errors)."""
        with self._lock:
            if self._proc is None:
                self.start()
            elif not self.running:
                # The loaded build is gone with the process; make the caller start over explicitly
                raise PobEngineDied(f"PoB engine is not running\n{self.stderr_tail()}")
            assert self._proc is not None and self._proc.stdin is not None
            req_id = next(self._ids)
            msg = {"id": req_id, "method": method, "params": params}
            try:
                self._proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
                self._proc.stdin.flush()
            except OSError as exc:
                raise PobEngineDied(f"cannot write to PoB engine: {exc}\n{self.stderr_tail()}") from exc
            resp = self._wait_response(req_id, timeout or self._call_timeout)
        if "error" in resp:
            err = resp["error"]
            raise PobEngineError(err.get("message", "unknown error"), err.get("traceback"))
        return resp.get("result")

    # -- build lifecycle ---------------------------------------------------

    def new_build(self, cls: str | None = None, ascendancy: str | None = None, level: int | None = None) -> dict:
        """Empty build; optionally pick class (e.g. "Witch"), ascendancy and a fixed level."""
        params: dict[str, Any] = {}
        if cls:
            params["class"] = cls
        if ascendancy:
            params["ascendancy"] = ascendancy
        if level:
            params["level"] = level
        return self.call("new_build", **params)

    def load_build(
        self,
        xml: str | None = None,
        code: str | None = None,
        path: str | Path | None = None,
        name: str | None = None,
    ) -> dict:
        """Load a build from XML text, a build code, or a file holding either. Returns the summary."""
        if path is not None:
            text = Path(path).read_text(encoding="utf-8")
            if looks_like_xml(text):
                xml = text
            else:
                code = text
            name = name or Path(path).stem
        if xml is None and code is not None:
            xml = decode_build_code(code)
        if xml is None:
            raise ValueError("pass xml, code or path")
        params: dict[str, Any] = {"xml": xml}
        if name:
            params["name"] = name
        return self.call("load_build", **params)

    def export_xml(self) -> str:
        return self.call("export_build")["xml"]

    def export_code(self) -> str:
        return encode_build_code(self.export_xml())

    # -- queries -----------------------------------------------------------

    def summary(self, raw_items: bool = False) -> dict:
        """Class, level, skills, equipped items, keystones/notables of the loaded build."""
        return self.call("summary", raw=raw_items)

    def stats(self, fields: Iterable[str] | str | None = None) -> dict[str, Any]:
        """Calculated stats. fields=None -> default set, "all" -> every scalar output."""
        return self.call("stats", **_fields_param(fields))

    def what_if(self, variants: list[dict], fields: Iterable[str] | str | None = None) -> dict:
        """Evaluate hypothetical changes without modifying the build.

        Each variant is one of:
          {"label": ..., "item": {"raw": <item text>, "slot": "Ring 1"}}      slot optional
          {"label": ..., "add_nodes": [<id or name>, ...], "path": True}      path: include travel nodes
          {"label": ..., "remove_nodes": [<id or name>, ...]}                 also removes dependants
        Returns {"base": stats, "variants": [{"label", "stats", "delta", "info"} | {"label", "error"}]}.
        """
        return self.call("what_if", variants=variants, **_fields_param(fields))

    def search_uniques(
        self,
        query: str | None = None,
        item_type: str | None = None,
        slot: str | None = None,
        limit: int = 50,
        raw: bool = False,
    ) -> list[dict]:
        params: dict[str, Any] = {"limit": limit, "raw": raw}
        if query:
            params["query"] = query
        if item_type:
            params["type"] = item_type
        if slot:
            params["slot"] = slot
        return self.call("search_uniques", **params) or []

    def find_nodes(
        self,
        query: str | None = None,
        node_type: str | None = None,
        reachable: bool = False,
        allocated: bool | None = None,
        limit: int = 50,
    ) -> list[dict]:
        params: dict[str, Any] = {"limit": limit, "reachable": reachable}
        if query:
            params["query"] = query
        if node_type:
            params["type"] = node_type
        if allocated is not None:
            params["allocated"] = allocated
        return self.call("find_nodes", **params) or []

    # -- mutations ---------------------------------------------------------

    def add_skill(self, text: str, main: bool = False) -> dict:
        """Add a socket group in PoB paste format, e.g. "Fireball 20/0  1\\nSpell Echo 20/0  1"."""
        return self.call("add_skill", text=text, main=main)

    def set_main_skill(self, index: int, fields: Iterable[str] | str | None = None) -> dict:
        return self.call("set_main_skill", index=index, **_fields_param(fields))

    def set_level(self, level: int) -> dict:
        return self.call("set_level", level=level)

    def equip_item(self, raw: str, slot: str | None = None, normalise: bool = False) -> dict:
        params: dict[str, Any] = {"raw": raw, "normalise": normalise}
        if slot:
            params["slot"] = slot
        return self.call("equip_item", **params)

    def allocate_nodes(self, nodes: list[int | str]) -> list[dict]:
        return self.call("allocate_nodes", nodes=nodes)

    def deallocate_nodes(self, nodes: list[int | str]) -> list[dict]:
        return self.call("deallocate_nodes", nodes=nodes)


def _fields_param(fields: Iterable[str] | str | None) -> dict[str, Any]:
    if fields is None:
        return {}
    if isinstance(fields, str):
        return {"fields": "all" if fields == "all" else [fields]}
    return {"fields": list(fields)}
