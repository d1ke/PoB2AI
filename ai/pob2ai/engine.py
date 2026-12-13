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
import re
import socket
import subprocess
import threading
import time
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
    """Client for a PoB engine: a headless process (default) or a running PoB window (connect_gui)."""

    def __init__(
        self,
        luajit: str | Path | None = None,
        startup_timeout: float = 120.0,
        call_timeout: float = 300.0,
    ):
        self._luajit = Path(luajit) if luajit else None
        self._startup_timeout = startup_timeout
        self._call_timeout = call_timeout
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._responses: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._stderr_tail: collections.deque[str] = collections.deque(maxlen=200)
        self._proc: subprocess.Popen[bytes] | None = None
        self._sock: socket.socket | None = None
        self._eof = False
        self._window_repo: Path | None = None
        self.mode = "headless"
        self.info: dict[str, Any] = {}

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> "PobEngine":
        """Start a headless PoB process (no-op if already started or connected)."""
        if self._proc is not None or self._sock is not None:
            return self
        luajit = self._luajit or paths.find_luajit()
        self._proc = subprocess.Popen(
            [str(luajit), str(paths.SERVER_LUA)],
            cwd=paths.src_dir(),
            env=paths.engine_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        threading.Thread(target=self._read_responses, args=(self._proc.stdout,), daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        ready = self._wait_response(0, self._startup_timeout)
        if "error" in ready:
            self.close()
            raise PobEngineDied(f"{ready['error'].get('message')}\n{self.stderr_tail()}")
        self.info = ready["result"]["info"]
        return self

    @classmethod
    def connect_gui(cls, info_file: str | Path | None = None, timeout: float = 10.0, wait: float = 0.0) -> "PobEngine":
        """Connect to a running Path of Building window through the PoB2AI bridge.

        In the GUI the open build belongs to the user: only read methods, what_if and the
        compare_* methods are allowed. Do edits in a headless engine and show them with compare_add.
        wait: keep retrying for this many seconds (e.g. until the user brings an idle PoB window up).
        """
        deadline = time.monotonic() + wait
        while True:
            try:
                return cls._connect_gui_once(info_file, timeout)
            except PobEngineDied:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(1.0)

    @classmethod
    def _connect_gui_once(cls, info_file: str | Path | None, timeout: float) -> "PobEngine":
        info_path = Path(info_file) if info_file else paths.gui_bridge_info_file()
        try:
            bridge = json.loads(info_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise PobEngineDied(f"{info_path} not found: is Path of Building (PoB2AI fork) running?") from None
        try:
            sock = socket.create_connection((bridge["host"], bridge["port"]), timeout=timeout)
        except OSError as exc:
            raise PobEngineDied(f"cannot connect to PoB at {bridge['host']}:{bridge['port']} ({exc}); is it running?") from exc
        sock.settimeout(None)
        engine = cls(call_timeout=timeout * 30)
        engine.mode = "gui"
        engine._sock = sock
        # The bridge writes its info file to <checkout>/ai/.gui_bridge.json: screenshots land in that checkout
        window_repo = info_path.resolve().parent.parent
        if (window_repo / "runtime").is_dir():
            engine._window_repo = window_repo
        threading.Thread(target=engine._read_responses, args=(sock.makefile("rb"),), daemon=True).start()
        try:
            hello = engine._request("hello", {"token": bridge["token"]}, timeout)
        except Exception:
            engine.close()
            raise
        engine.info = hello["info"]
        return engine

    def close(self) -> None:
        proc, self._proc = self._proc, None
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.sendall((json.dumps({"id": next(self._ids), "method": "shutdown"}) + "\n").encode("utf-8"))
            except OSError:
                pass
            sock.close()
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
        if self._sock is not None:
            return not self._eof
        return self._proc is not None and self._proc.poll() is None

    def stderr_tail(self, lines: int = 30) -> str:
        return "\n".join(list(self._stderr_tail)[-lines:])

    # -- protocol ----------------------------------------------------------

    def _read_responses(self, stream: Any) -> None:
        try:
            for raw in stream:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("{"):
                    if line:
                        self._stderr_tail.append(f"[stdout] {line}")
                    continue
                try:
                    self._responses.put(json.loads(line))
                except json.JSONDecodeError:
                    self._stderr_tail.append(f"[stdout] {line}")
        except (OSError, ValueError):
            pass
        finally:
            self._eof = True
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
                raise PobEngineDied(f"PoB engine connection closed\n{self.stderr_tail()}")
            if msg.get("id") == req_id:
                return msg
            if msg.get("id") is None and "error" in msg:
                raise PobEngineError(msg["error"].get("message", "protocol error"))

    def _write(self, data: bytes) -> None:
        if self._sock is not None:
            self._sock.sendall(data)
        else:
            assert self._proc is not None and self._proc.stdin is not None
            self._proc.stdin.write(data)
            self._proc.stdin.flush()

    def _request(self, method: str, params: dict[str, Any], timeout: float | None) -> Any:
        req_id = next(self._ids)
        msg = {"id": req_id, "method": method, "params": params}
        try:
            self._write((json.dumps(msg) + "\n").encode("utf-8"))
        except OSError as exc:
            raise PobEngineDied(f"cannot write to PoB engine: {exc}\n{self.stderr_tail()}") from exc
        resp = self._wait_response(req_id, timeout or self._call_timeout)
        if "error" in resp:
            err = resp["error"]
            raise PobEngineError(err.get("message", "unknown error"), err.get("traceback"))
        return resp.get("result")

    def call(self, method: str, timeout: float | None = None, **params: Any) -> Any:
        """Send one request and return its result (raises PobEngineError on engine errors)."""
        with self._lock:
            if self._proc is None and self._sock is None:
                self.start()
            elif not self.running:
                # The loaded build (or the GUI connection) is gone; make the caller start over explicitly
                raise PobEngineDied(f"PoB engine is not running\n{self.stderr_tail()}")
            return self._request(method, params, timeout)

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

    def open_build(
        self,
        xml: str | None = None,
        code: str | None = None,
        path: str | Path | None = None,
        name: str | None = None,
        discard_unsaved: bool = False,
        wait: float = 60.0,
    ) -> dict:
        """Open a build in the PoB window (when a task needs it) and wait until it is loaded.

        Refuses to replace a build with unsaved changes unless discard_unsaved. In headless engines this
        is load_build. Returns the summary of the opened build.
        """
        if path is not None:
            text = Path(path).read_text(encoding="utf-8")
            xml, code = (text, None) if looks_like_xml(text) else (None, text)
            name = name or Path(path).stem
        if xml is None and code is not None:
            xml = decode_build_code(code)
        if xml is None:
            raise ValueError("pass xml, code or path")
        result = self.call("open_build", xml=xml, name=name or "PoB2AI build", discard_unsaved=discard_unsaved)
        if self.mode != "gui":
            return result
        cls = re.search(r'<Build\b[^>]*\bclassName="([^"]*)"', xml)
        level = re.search(r'<Build\b[^>]*\blevel="(\d+)"', xml)
        return self.wait_for_build(
            {"class": cls.group(1) if cls else None, "level": int(level.group(1)) if level else None}, wait=wait
        )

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

    def rank_supports(
        self, group: int | None = None, fields: Iterable[str] | str | None = None,
        mode: str = "both", include_lineage: bool = True,
    ) -> dict:
        """Raw support gem evaluation for a socket group (see advisor.rank_supports for a ranked view)."""
        params: dict[str, Any] = {"mode": mode, "include_lineage": include_lineage, **_fields_param(fields)}
        if group is not None:
            params["group"] = group
        return self.call("rank_supports", **params)

    def affix_values(
        self, slot: str, base: str | None = None, item_level: int | None = None, tiers: str = "best",
        types: list[str] | None = None, fields: Iterable[str] | str | None = None, calc: bool = True,
    ) -> dict:
        """What each affix that can roll on the slot's base adds to the build (best tier per group by default).
        base: evaluate a fresh rare of that base instead of the equipped item. calc=False: only the mod pool."""
        params: dict[str, Any] = {"slot": slot, "tiers": tiers, "calc": calc, **_fields_param(fields)}
        if base:
            params["base"] = base
        if item_level:
            params["item_level"] = item_level
        if types:
            params["types"] = types
        return self.call("affix_values", **params)

    def get_config(self, names: Iterable[str] | None = None) -> dict:
        """Config tab inputs: {"values": set inputs, "defaults": PoB defaults of unset ones}."""
        return self.call("get_config", **({"vars": list(names)} if names else {}))

    def set_config(self, **values: Any) -> dict:
        """Set config inputs (headless only), e.g. set_config(resistancePenalty=-20, enemyLevel=30)."""
        return self.call("set_config", values=values)

    def search_uniques(
        self,
        query: str | None = None,
        item_type: str | None = None,
        slot: str | None = None,
        limit: int = 50,
        raw: bool = False,
        max_level: int | bool | None = None,
    ) -> list[dict]:
        """max_level: only items with a level requirement up to this; True = the build's level."""
        params: dict[str, Any] = {"limit": limit, "raw": raw}
        if max_level is not None:
            params["max_level"] = max_level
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

    def mod_support(
        self,
        categories: Iterable[str] | None = None,
        fresh: bool = False,
        max_owners: int = 8,
    ) -> dict:
        """Which mod lines PoB parses, per data category (headless only; a few seconds).

        categories: e.g. ["affix:Item", "unique", "tree"] (a prefix selects all its categories).
        fresh: re-parse with the current ModParser.lua instead of Data/ModCache.lua (~15 s).
        Returns {source, categories: {name: {lines, ok, ignored, partial, unsupported}},
        uniques: {total, withIssues}, lines: [{category, status, template, example, unparsed, count, owners}]};
        see pob2ai.mod_support for percentages and triage.
        """
        params: dict[str, Any] = {"fresh": fresh, "maxOwners": max_owners}
        if categories:
            params["categories"] = list(categories)
        return self.call("mod_support", **params)

    # -- mutations ---------------------------------------------------------

    def add_skill(self, text: str, main: bool = False) -> dict:
        """Add a socket group in PoB paste format, e.g. "Fireball 20/0  1\\nSpell Echo 20/0  1"."""
        return self.call("add_skill", text=text, main=main)

    def skill_breakdown(self, group: int | None = None) -> dict:
        """Damage of every skill and stat set of a socket group (default: the main one), like the in-game skill
        window: per hand damage ranges by type, average hit, hit chance, crit, speed, DPS. The build is unchanged."""
        return self.call("skill_breakdown", **({} if group is None else {"group": group}))

    def set_main_skill(self, index: int, fields: Iterable[str] | str | None = None) -> dict:
        return self.call("set_main_skill", index=index, **_fields_param(fields))

    def set_level(self, level: int) -> dict:
        return self.call("set_level", level=level)

    def equip_item(self, raw: str, slot: str | None = None, normalise: bool = False) -> dict:
        params: dict[str, Any] = {"raw": raw, "normalise": normalise}
        if slot:
            params["slot"] = slot
        return self.call("equip_item", **params)

    def replace_gem(
        self, gem: str, group: int | None = None, replaces: str | None = None, index: int | None = None,
        level: int | None = None, quality: int | None = None,
    ) -> dict:
        """Put a gem into a socket group (headless): swap out `replaces`, or set slot `index`, or append."""
        params: dict[str, Any] = {"gem": gem}
        for key, value in (("group", group), ("replaces", replaces), ("index", index), ("level", level), ("quality", quality)):
            if value is not None:
                params[key] = value
        return self.call("replace_gem", **params)

    def add_item_mod(self, slot: str, lines: list[str], roll: float = 0.5) -> dict:
        """Add an explicit mod (e.g. a crafted affix) to the item in a slot (headless).
        Ranges like "(28-40)" are rolled at `roll` (0 = min, 1 = max)."""
        item = self.summary(raw_items=True)["items"].get(slot)
        if not item:
            raise PobEngineError(f"no item equipped in {slot}")
        raw = item["raw"].rstrip("\n") + "\n" + "\n".join(resolve_ranges(line, roll) for line in lines)
        return self.equip_item(raw, slot=slot)

    def allocate_nodes(self, nodes: list[int | str]) -> list[dict]:
        return self.call("allocate_nodes", nodes=nodes)

    def deallocate_nodes(self, nodes: list[int | str]) -> list[dict]:
        return self.call("deallocate_nodes", nodes=nodes)


    def wait_for_build(self, expect: dict[str, Any] | None = None, wait: float = 0.0, poll: float = 2.0) -> dict:
        """Return the summary once the open build matches expect (keys of summary(): "class",
        "ascendancy", "level"); keep checking for `wait` seconds (e.g. while the user opens it in PoB).
        Raises PobEngineError if no matching build is open in time."""
        expect = {k: v for k, v in (expect or {}).items() if v is not None}
        deadline = time.monotonic() + wait
        while True:
            try:
                summary = self.summary()
                mismatch = {k: summary.get(k) for k, v in expect.items() if summary.get(k) != v}
            except PobEngineError as exc:  # e.g. no build open yet
                summary, mismatch = None, {"error": str(exc)}
            if not mismatch:
                return summary
            if time.monotonic() >= deadline:
                raise PobEngineError(f"the open build does not match {expect}: {mismatch}")
            time.sleep(poll)

    def screenshot(self, timeout: float = 15.0) -> Path:
        """Screenshot of the PoB window (GUI connections only); returns the saved image path."""
        folder = (self._window_repo or paths.repo_root()) / "runtime" / "SimpleGraphic" / "Screenshots"
        before = set(folder.glob("*")) if folder.is_dir() else set()
        self.call("screenshot")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            new = [p for p in (folder.glob("*") if folder.is_dir() else []) if p not in before]
            if new:
                path = max(new, key=lambda p: p.stat().st_mtime)
                time.sleep(0.3)  # let the writer finish
                return path
            time.sleep(0.2)
        raise PobEngineError(f"no screenshot appeared in {folder} within {timeout}s")

    def text_width(self, texts: Iterable[str], height: int = 16, font: str = "VAR") -> list[int]:
        """Pixel widths of texts as the PoB window draws them (DrawStringWidth; GUI connections only),
        e.g. to check that proposal labels line up. Dropdowns use height 16, font "VAR"."""
        return self.call("text_width", texts=list(texts), height=height, font=font) or []

    # -- Compare tab (how suggestions are shown in the GUI) ----------------

    def compare_add(self, xml: str, label: str, show: bool = False, fields: Iterable[str] | str | None = None) -> dict:
        """Add a build to the Compare tab as "AI: <label>". Returns index, base/stats/delta vs the open build.
        The label must be ASCII (PoB's fonts have no other glyphs)."""
        from .proposals import check_ascii

        return self.call("compare_add", xml=xml, label=check_ascii(label), show=show, **_fields_param(fields))

    def compare_list(self) -> list[dict]:
        return self.call("compare_list") or []

    def compare_remove(self, index: int | None = None, label: str | None = None) -> list[dict]:
        """Remove one agent-added comparison (user comparisons are protected)."""
        params: dict[str, Any] = {}
        if index is not None:
            params["index"] = index
        if label is not None:
            params["label"] = label
        return self.call("compare_remove", **params) or []

    def compare_clear(self) -> list[dict]:
        """Remove all agent-added comparisons."""
        return self.call("compare_clear") or []

    def compare_show(self, view: str | None = None, index: int | None = None, label: str | None = None) -> dict:
        """Switch the window to the Compare tab: view (summary, tree, skills, items, calcs, config) and/or the
        comparison entry to select (index or exact label). Only changes what the window shows (GUI only)."""
        params: dict[str, Any] = {}
        if view is not None:
            params["view"] = view
        if index is not None:
            params["index"] = index
        if label is not None:
            params["label"] = label
        return self.call("compare_show", **params)

    # -- applying changes ---------------------------------------------------

    def apply_change(self, change: dict) -> None:
        """Apply one change to the build (headless only). Keys (any combination):
        level N, item {raw, slot}, add_nodes [...], remove_nodes [...], skill "<paste text>",
        gem {name, group?, replaces? | index?, level?, quality?}, add_mod {slot, lines [...], roll?},
        main_skill <socket group index>."""
        if change.get("level"):
            self.set_level(change["level"])
        if "item" in change:
            item = change["item"]
            self.equip_item(item["raw"], slot=item.get("slot"), normalise=item.get("normalise", False))
        if change.get("add_nodes"):
            self.allocate_nodes(change["add_nodes"])
        if change.get("remove_nodes"):
            self.deallocate_nodes(change["remove_nodes"])
        if change.get("skill"):
            self.add_skill(change["skill"])
        if "gem" in change:
            gem = change["gem"]
            self.replace_gem(gem["name"], group=gem.get("group"), replaces=gem.get("replaces"), index=gem.get("index"),
                             level=gem.get("level"), quality=gem.get("quality"))
        if "add_mod" in change:
            mod = change["add_mod"]
            self.add_item_mod(mod["slot"], mod["lines"], roll=mod.get("roll", 0.5))
        if change.get("main_skill"):
            self.set_main_skill(change["main_skill"])


def propose_to_gui(
    gui: "PobEngine",
    label: str | None = None,
    changes: list[dict] | tuple = (),
    headless: "PobEngine | None" = None,
    show: bool = True,
    fields: Iterable[str] | str | None = None,
    *,
    comment: str | None = None,
    price: float | None = None,
    exalted_per_divine: float | None = None,
    lang: str = "en",
    source_xml: str | None = None,
) -> dict:
    """Copy the build open in the GUI, apply changes in a headless engine and add the result
    to the GUI's Compare tab. The user's open build is never modified.

    Label: pass `comment` (English: PoB fonts are ASCII-only) and `price` (divine; 0 = nothing to buy, None = unknown)
    to get the standard "AI [price] +X% DPS; +Y% EHP; comment" label, with DPS/EHP computed by the engine
    (see proposals.py); or pass a ready `label` as is.
    source_xml: start from this build (e.g. one planned in the headless engine) instead of a copy of the open
    build; the label's DPS/EHP are still relative to the open build.
    """
    from .proposals import DPS_FIELD, EHP_FIELD, label_from_stats

    if (label is None) == (comment is None):
        raise ValueError("pass either label or comment")
    own = headless is None
    engine = headless or PobEngine().start()
    try:
        if source_xml is None:
            engine.load_build(xml=gui.export_xml())
            base = engine.stats([DPS_FIELD, EHP_FIELD]) if comment is not None else None
        else:
            base = gui.stats([DPS_FIELD, EHP_FIELD]) if comment is not None else None
            engine.load_build(xml=source_xml)
        for change in changes:
            engine.apply_change(change)
        if comment is not None:
            stats = engine.stats([DPS_FIELD, EHP_FIELD])
            label = label_from_stats(comment, base, stats, price, exalted_per_divine, lang)
        variant_xml = engine.export_xml()
    finally:
        if own:
            engine.close()
    return gui.compare_add(variant_xml, label, show=show, fields=fields)


_RANGE = re.compile(r"\((-?\d+(?:\.\d+)?)-(-?\d+(?:\.\d+)?)\)")


def resolve_ranges(line: str, roll: float = 0.5) -> str:
    """"Adds (1-3) to (28-40) Lightning Damage" -> "Adds 2 to 34 Lightning Damage" (roll 0.5)."""
    def pick(m: re.Match) -> str:
        lo, hi = float(m.group(1)), float(m.group(2))
        value = lo + (hi - lo) * roll
        decimals = "." in m.group(1) or "." in m.group(2)
        return f"{value:.1f}" if decimals else str(int(round(value)))
    return _RANGE.sub(pick, line)


def _fields_param(fields: Iterable[str] | str | None) -> dict[str, Any]:
    if fields is None:
        return {}
    if isinstance(fields, str):
        return {"fields": "all" if fields == "all" else [fields]}
    return {"fields": list(fields)}
