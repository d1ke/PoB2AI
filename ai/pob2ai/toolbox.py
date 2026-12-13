"""Agent tools over one long-lived engine: the logic behind the MCP server (pob2ai.mcp_server).

No third-party dependencies: the MCP SDK only lives in mcp_server.py, which registers these methods as tools.
Every method returns compact JSON-able data (no raw item text unless asked, numbers rounded to 6 significant
digits, empty fields dropped) and raises ToolboxError (or an engine/market error) with a message an agent can act on.

    box = Toolbox()
    box.load_build(path="build.xml")
    box.what_if([{"label": "ring", "item": {"unique": "Andvarius", "slot": "Ring 1"}}])
    box.close()

State: one headless PobEngine (started on first use, ~2 s) holding the working build; a connection to the PoB
window (PobEngine.connect_gui) made on demand; poe.ninja Market objects renewed every 30 minutes. All calls are
serialised with a lock, so tools that change the build and restore it (best_support_set, proposals) never
interleave.

Window rules (CLAUDE.md): the build open in the window is the user's. Window tools only read it, open a build
when asked, and add or remove the agent's own Compare entries ("AI ..." labels, ASCII only); edits happen in
the headless engine.
"""

from __future__ import annotations

import math
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable

from . import advisor
from .buildcode import decode_build_code, encode_build_code, looks_like_xml
from .engine import PobEngine, PobEngineDied, PobEngineError, propose_to_gui
from .market import Market, MarketError
from .proposals import DPS_FIELD, EHP_FIELD, check_ascii

# What `stats` returns by default (PoB's own default set has 100+ fields, mostly minion stats)
KEY_STATS = [
    "CombinedDPS", "TotalDPS", "TotalDotDPS", "AverageHit", "Speed", "CritChance", "HitChance",
    "Life", "LifeUnreserved", "EnergyShield", "Mana", "ManaUnreserved", "Spirit", "SpiritUnreserved",
    "Armour", "Evasion", "BlockChance", "TotalEHP",
    "FireResist", "ColdResist", "LightningResist", "ChaosResist", "Str", "Dex", "Int", "MovementSpeedMod",
]
# Shown after loading or changing a build
BRIEF_STATS = [
    "CombinedDPS", "Life", "EnergyShield", "Mana", "Spirit", "TotalEHP",
    "FireResist", "ColdResist", "LightningResist", "ChaosResist",
]
MARKET_TTL = 1800.0
MAX_WAIT = 120.0


class ToolboxError(RuntimeError):
    """A tool cannot do what was asked; the message says why and what to do instead."""


# -- compact output -------------------------------------------------------------


def compact(value: Any) -> Any:
    """Round floats to 6 significant digits (inf/nan -> None), recursively."""
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        rounded = float(f"{value:.6g}")
        return int(rounded) if rounded.is_integer() and abs(rounded) < 1e15 else rounded
    if isinstance(value, dict):
        return {k: compact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [compact(v) for v in value]
    return value


def _drop_empty(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v not in (None, [], {}, "")}


def _lines(entries: Iterable[dict] | None) -> list[str]:
    """Mod lines as plain strings; lines PoB cannot calculate are marked."""
    return [e["line"] + ("" if e.get("supported", True) else " (not supported by PoB)") for e in entries or []]


def compact_item(item: dict[str, Any], raw: bool = False) -> dict[str, Any]:
    out = {
        "name": item.get("name"),
        "rarity": item.get("rarity"),
        "base": item.get("baseName"),
        "levelReq": item.get("levelReq"),
        "requirements": {k: v for k, v in (item.get("requirements") or {}).items() if k != "level"},
        "enchants": _lines(item.get("enchants")),
        "implicits": _lines(item.get("implicits")),
        "explicits": _lines(item.get("explicits")),
        "runes": _lines(item.get("runes")) if item.get("runes") and isinstance(item["runes"][0], dict) else item.get("runes"),
    }
    if raw and item.get("raw"):
        out["raw"] = item["raw"]
    return _drop_empty(out)


def compact_gem(gem: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"name": gem.get("name"), "level": gem.get("level")}
    if gem.get("quality"):
        out["quality"] = gem["quality"]
    if gem.get("support"):
        out["support"] = True
    if gem.get("enabled") is False:
        out["enabled"] = False
    return out


def compact_summary(summary: dict[str, Any], raw_items: bool = False) -> dict[str, Any]:
    groups = []
    for g in summary.get("socketGroups") or []:
        entry: dict[str, Any] = {"index": g.get("index"), "label": g.get("label"),
                                 "gems": [compact_gem(gem) for gem in g.get("gems") or []]}
        if g.get("main"):
            entry["main"] = True
        if g.get("enabled") is False:
            entry["enabled"] = False
        if g.get("slot"):
            entry["slot"] = g["slot"]
        groups.append(entry)
    out = {
        "class": summary.get("class"),
        "ascendancy": summary.get("ascendancy"),
        "level": summary.get("level"),
        "mainSocketGroup": summary.get("mainSocketGroup"),
        "skills": groups,
        "items": {slot: compact_item(item, raw_items) for slot, item in (summary.get("items") or {}).items()},
        "tree": _drop_empty(dict(summary.get("tree") or {})),
    }
    return _drop_empty(out)


def compact_price(price: Any) -> dict[str, Any] | None:
    """Price (or Price.to_dict()) -> {divine, exalted, listings?, lowConfidence?}."""
    if price is None:
        return None
    d = price.to_dict() if hasattr(price, "to_dict") else dict(price)
    out: dict[str, Any] = {"divine": d.get("divine"), "exalted": d.get("exalted")}
    if d.get("listings") is not None:
        out["listings"] = d["listings"]
    if d.get("low_confidence"):
        out["lowConfidence"] = True
    return compact(out)


_LUA_ERROR_PREFIX = re.compile(r"^(?:\.\.\.)?[^\n]*?\.lua:\d+: ")


def clean_error(message: str) -> str:
    """Drop the Lua file:line prefix (with this machine's paths) from engine errors."""
    first = str(message).split("\n", 1)[0]
    return _LUA_ERROR_PREFIX.sub("", first)


def _nonzero(delta: dict[str, Any] | None) -> dict[str, Any]:
    return {k: v for k, v in (delta or {}).items() if v}


# Support tier limits (see gamedata.max_uncut_tier_for_level): "level" = what drops at the build's character level,
# right for the first character in a league; later characters in the league can use any tier (5)
TIER_BY_LEVEL_NOTE = ("maxUncutTier: highest support tier used. By default the tier whose uncut support gems drop at "
                      "the build's character level (tier 2 from area level 16, 3 from 33, 4 from 45, 5 from 55): right "
                      "for the first character in a league. Later characters in a league can use any tier: max_uncut_tier=5.")


def tier_arg(value: Any) -> int | str | None:
    """max_uncut_tier as tools take it -> the advisor's form: None/"level" -> "level", "any" -> None (no limit), 1-5."""
    if value is None or value == advisor.BY_LEVEL:
        return advisor.BY_LEVEL
    if value == "any":
        return None
    try:
        tier = int(value)
    except (TypeError, ValueError):
        tier = 0
    if not 1 <= tier <= 5:
        raise ToolboxError(f"max_uncut_tier must be 'level', 'any' or 1-5, not {value!r}")
    return tier


# -- the toolbox -----------------------------------------------------------------


class Toolbox:
    def __init__(
        self,
        engine_factory: Callable[[], PobEngine] | None = None,
        gui_info_file: str | Path | None = None,
        market_factory: Callable[..., Market] | None = None,
    ):
        self._engine_factory = engine_factory or PobEngine
        self._gui_info_file = Path(gui_info_file) if gui_info_file else None
        self._market_factory = market_factory or Market
        self._lock = threading.RLock()
        self._engine: PobEngine | None = None
        self._gui: PobEngine | None = None
        self._markets: dict[str, tuple[Market, float]] = {}
        self.loaded: dict[str, Any] | None = None  # what the working build came from

    # -- resources ------------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            for engine in (self._engine, self._gui):
                if engine is not None:
                    try:
                        engine.close()
                    except Exception:
                        pass
            self._engine = self._gui = None

    def engine(self) -> PobEngine:
        """The headless engine (started on first use; restarted if it died, which loses the build)."""
        if self._engine is not None and not self._engine.running:
            self._engine.close()
            self._engine = None
            if self.loaded is not None:
                self.loaded = None
                raise ToolboxError("the PoB engine stopped and was restarted: the working build is lost, load it again")
        if self._engine is None:
            self._engine = self._engine_factory()
            self._engine.start()
        return self._engine

    def _build(self) -> PobEngine:
        if self.loaded is None:
            raise ToolboxError("no build loaded: call load_build (build code, XML, file or from_window) or new_build first")
        return self.engine()

    def gui(self, wait: float = 0.0) -> PobEngine:
        """Connection to the PoB window (kept open; reconnects when the window was restarted)."""
        if self._gui is not None and self._gui.running:
            return self._gui
        if self._gui is not None:
            self._gui.close()
            self._gui = None
        try:
            self._gui = PobEngine.connect_gui(self._gui_info_file, wait=min(max(wait, 0.0), MAX_WAIT))
        except PobEngineDied as exc:
            raise ToolboxError(
                f"cannot reach the Path of Building window ({str(exc).splitlines()[0].rstrip('?.')}). Ask the user to "
                "start PoB (PoB2AI fork) or bring its window up, then retry (or pass wait=seconds)") from None
        return self._gui

    def _gui_call(self, fn: Callable[[PobEngine], Any], wait: float = 0.0) -> Any:
        gui = self.gui(wait)
        try:
            return fn(gui)
        except PobEngineDied:
            gui.close()
            self._gui = None
            raise

    def market(self, league: str | None = None) -> Market:
        key = league or ""
        cached = self._markets.get(key)
        if cached is None or time.monotonic() - cached[1] > MARKET_TTL:
            cached = (self._market_factory(league=league), time.monotonic())
            self._markets[key] = cached
        return cached[0]

    def _market_or_none(self, prices: bool, league: str | None, notes: list[str]) -> Market | None:
        if not prices:
            return None
        try:
            market = self.market(league)
            market.rates()  # fail early if poe.ninja is unreachable and nothing is cached
            return market
        except MarketError as exc:
            notes.append(f"prices unavailable ({exc})")
            return None

    def _exalted_per_divine(self) -> float | None:
        try:
            return self.market().rates().get("exalted")
        except MarketError:
            return None

    # -- input helpers ----------------------------------------------------------

    @staticmethod
    def _xml_from(build: str | None, path: str | None) -> tuple[str, str]:
        if (build is None) == (path is None):
            raise ToolboxError("pass exactly one of: build (code or XML text), path (file), from_window")
        if path is not None:
            p = Path(path).expanduser()
            if not p.is_file():
                raise ToolboxError(f"no such file: {p}")
            text = p.read_text(encoding="utf-8").strip()
            source = str(p)
        else:
            text = build.strip()
            source = "xml" if looks_like_xml(text) else "build code"
        return (text if looks_like_xml(text) else decode_build_code(text)), source

    def _resolve_item(self, engine: PobEngine, item: dict[str, Any]) -> dict[str, Any]:
        """{"unique": "Title[, Base]", "slot"?} -> {"raw": <PoB item text>, "slot"?}; raw items pass through."""
        if "raw" in item:
            return {k: v for k, v in item.items() if k != "unique"}
        name = item.get("unique")
        if not name:
            raise ToolboxError("an item needs `raw` (item text) or `unique` (unique name)")
        title = name.split(",", 1)[0].strip()
        candidates = engine.search_uniques(query=title, raw=True, limit=200)
        wanted = name.strip().lower()
        exact = [c for c in candidates if c["name"].lower() == wanted] or [
            c for c in candidates if (c.get("title") or c["name"].split(",", 1)[0]).lower() == title.lower()]
        if not exact:
            close = sorted({c["name"] for c in candidates})[:8]
            raise ToolboxError(f"unknown unique {name!r}" + (f"; similar: {', '.join(close)}" if close else ""))
        resolved = {"raw": exact[0]["raw"]}
        if item.get("slot"):
            resolved["slot"] = item["slot"]
        return resolved

    def _resolve_changes(self, engine: PobEngine, changes: Iterable[dict]) -> list[dict]:
        out = []
        for change in changes:
            change = dict(change)
            if "item" in change:
                change["item"] = self._resolve_item(engine, change["item"])
            out.append(change)
        return out

    # -- build --------------------------------------------------------------------

    def _loaded_result(self, engine: PobEngine, raw_items: bool = False) -> dict[str, Any]:
        return compact({"loaded": self.loaded, "summary": compact_summary(engine.summary(raw_items), raw_items),
                        "stats": engine.stats(BRIEF_STATS)})

    def load_build(self, build: str | None = None, path: str | None = None, from_window: bool = False,
                   name: str | None = None) -> dict[str, Any]:
        with self._lock:
            if from_window:
                if build is not None or path is not None:
                    raise ToolboxError("pass exactly one of: build, path, from_window")
                xml = self._gui_call(lambda gui: gui.export_xml())
                source = "window"
            else:
                xml, source = self._xml_from(build, path)
            engine = self.engine()
            self.loaded = None
            engine.load_build(xml=xml, name=name)
            self.loaded = {"source": source}
            return self._loaded_result(engine)

    def new_build(self, class_name: str | None = None, ascendancy: str | None = None,
                  level: int | None = None) -> dict[str, Any]:
        with self._lock:
            engine = self.engine()
            self.loaded = None
            engine.new_build(class_name, ascendancy, level)
            self.loaded = _drop_empty({"source": "new", "class": class_name, "ascendancy": ascendancy})
            return self._loaded_result(engine)

    def summary(self, raw_items: bool = False) -> dict[str, Any]:
        with self._lock:
            engine = self._build()
            return compact(compact_summary(engine.summary(raw_items), raw_items))

    def stats(self, fields: list[str] | None = None, all_fields: bool = False) -> dict[str, Any]:
        with self._lock:
            engine = self._build()
            return compact(engine.stats("all" if all_fields else (fields or KEY_STATS)))

    def skill_breakdown(self, group: int | None = None) -> dict[str, Any]:
        with self._lock:
            engine = self._build()
            return compact(engine.skill_breakdown(group))

    def get_config(self, names: list[str] | None = None) -> dict[str, Any]:
        with self._lock:
            return compact(self._build().get_config(names))

    def set_config(self, values: dict[str, Any]) -> dict[str, Any]:
        if not values:
            raise ToolboxError("values is empty: give config inputs, e.g. {\"resistancePenalty\": -20}")
        with self._lock:
            engine = self._build()
            before = engine.stats(BRIEF_STATS)
            config = engine.set_config(**values)
            after = engine.stats(BRIEF_STATS)
            return compact({"config": config.get("values", config), "stats": after,
                            "delta": _nonzero({k: (after.get(k) or 0) - (before.get(k) or 0) for k in after})})

    def what_if(self, variants: list[dict], fields: list[str] | None = None, include_stats: bool = False) -> dict[str, Any]:
        if not variants:
            raise ToolboxError("variants is empty")
        with self._lock:
            engine = self._build()
            prepared = []
            errors: dict[int, str] = {}
            for i, v in enumerate(variants):
                v = dict(v)
                v.setdefault("label", f"variant {i + 1}")
                if "item" in v:
                    try:
                        v["item"] = self._resolve_item(engine, v["item"])
                    except ToolboxError as exc:
                        errors[i] = str(exc)
                        continue
                prepared.append((i, v))
            result = engine.what_if([v for _, v in prepared], fields or BRIEF_STATS) if prepared else {"base": engine.stats(fields or BRIEF_STATS), "variants": []}
            rows: list[dict[str, Any] | None] = [None] * len(variants)
            for (i, _), row in zip(prepared, result["variants"]):
                if "error" in row:
                    rows[i] = {"label": row.get("label"), "error": clean_error(row["error"])}
                    continue
                out = {"label": row.get("label"), "delta": _nonzero(row.get("delta"))}
                if row.get("info"):
                    out["info"] = row["info"]
                if include_stats:
                    out["stats"] = row.get("stats")
                rows[i] = out
            for i, message in errors.items():
                rows[i] = {"label": variants[i].get("label") or f"variant {i + 1}", "error": message}
            return compact({"base": result["base"], "variants": rows})

    def apply_changes(self, changes: list[dict], fields: list[str] | None = None) -> dict[str, Any]:
        """Change the working build; all or nothing (the build is restored if a change fails)."""
        if not changes:
            raise ToolboxError("changes is empty")
        with self._lock:
            engine = self._build()
            fields = fields or BRIEF_STATS
            before_xml = engine.export_xml()
            before = engine.stats(fields)
            try:
                resolved = self._resolve_changes(engine, changes)
                for i, change in enumerate(resolved):
                    try:
                        engine.apply_change(change)
                    except (PobEngineError, KeyError, TypeError, ValueError) as exc:
                        raise ToolboxError(f"change {i + 1} failed: {clean_error(str(exc))}; the build is unchanged") from None
            except Exception:
                engine.load_build(xml=before_xml)
                raise
            after = engine.stats(fields)
            self.loaded = {**(self.loaded or {}), "modified": True}
            return compact({"applied": len(resolved), "stats": after,
                            "delta": _nonzero({k: (after.get(k) or 0) - (before.get(k) or 0) for k in after})})

    def export_build(self, fmt: str = "code") -> dict[str, Any]:
        with self._lock:
            xml = self._build().export_xml()
            if fmt == "xml":
                return {"xml": xml}
            if fmt != "code":
                raise ToolboxError("format must be 'code' or 'xml'")
            return {"code": encode_build_code(xml)}

    def search_uniques(self, query: str | None = None, item_type: str | None = None, slot: str | None = None,
                       max_level: int | None = None, limit: int = 20, raw: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            engine = self.engine()
            found = engine.search_uniques(query, item_type, slot, limit=limit, raw=raw, max_level=max_level)
            return compact([{**compact_item(u, raw), "type": u.get("type")} for u in found])

    def find_nodes(self, query: str | None = None, node_type: str | None = None, reachable: bool = False,
                   allocated: bool | None = None, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            engine = self._build() if (reachable or allocated is not None) else self.engine()
            return compact(engine.find_nodes(query, node_type, reachable=reachable, allocated=allocated, limit=limit))

    # -- advice ---------------------------------------------------------------------

    def rank_uniques(self, slots: list[str] | None = None, metric: str = "CombinedDPS", budget: float | None = None,
                     top: int = 10, prices: bool = True, league: str | None = None, min_gain: float = 0.0) -> dict[str, Any]:
        with self._lock:
            engine = self._build()
            notes: list[str] = []
            market = self._market_or_none(prices, league, notes)
            try:
                rows = advisor.rank_uniques(engine, slots=slots, metric=metric, market=market, budget=budget, min_gain=min_gain)
            except MarketError as exc:
                notes.append(f"prices unavailable ({exc})")
                market = None
                rows = advisor.rank_uniques(engine, slots=slots, metric=metric, min_gain=min_gain)
            base = engine.stats([metric])

        def row_out(r: dict) -> dict[str, Any]:
            out = {"slot": r["slot"], "name": r["name"], "replaces": r.get("replaces"), "levelReq": r.get("levelReq"),
                   "delta": _nonzero(r.get("delta"))}
            if "price" in r:
                out["price"] = compact_price(r["price"])
                out["gainPerDivine"] = r.get("gainPerDivine")
            return out

        out: dict[str, Any] = {"metric": metric, "base": base, "candidates": len(rows), "best": [row_out(r) for r in rows[:top]]}
        if market is not None:
            out["league"] = market.league
            out["bestValue"] = [row_out(r) for r in advisor.best_value(rows, top)]
            out["note"] = "price None = not tracked by poe.ninja; prices are the cheapest non-corrupted listing"
        if notes:
            out["warnings"] = notes
        return compact(out)

    def rank_nodes(self, node_type: str | None = "Notable", metric: str = "CombinedDPS", max_points: int | None = None,
                   top: int = 15) -> dict[str, Any]:
        with self._lock:
            engine = self._build()
            rows = advisor.rank_nodes(engine, node_type=node_type, metric=metric, max_points=max_points)
            base = engine.stats([metric])
        return compact({"metric": metric, "base": base, "candidates": len(rows), "best": [
            {"id": r["id"], "name": r["name"], "type": r["type"], "points": r["points"], "perPoint": r["perPoint"],
             "delta": _nonzero(r["delta"]), "stats": r.get("statsText")} for r in rows[:top]]})

    def rank_supports(self, group: int | None = None, metric: str = "CombinedDPS",
                      max_uncut_tier: int | str | None = "level", include_lineage: bool = True, top: int = 15,
                      prices: bool = True, league: str | None = None) -> dict[str, Any]:
        """max_uncut_tier: "level" (default, also None) = what drops at the build's level, 1-5, or "any" (no limit;
        gems outside the cutting window are flagged). Lineage gems are kept (they are bought) unless include_lineage=False."""
        limit = tier_arg(max_uncut_tier)
        with self._lock:
            engine = self._build()
            notes: list[str] = []
            market = self._market_or_none(prices, league, notes)
            max_uncut_tier = advisor.resolve_max_uncut_tier(engine, limit)
            # The advisor's limit also drops lineage gems; filter here instead
            result = advisor.rank_supports(engine, group=group, metric=metric, include_lineage=include_lineage,
                                           market=market, max_uncut_tier=None)
        rows = []
        for r in result["rows"]:
            cuttable = r.get("uncutTier") is not None and (max_uncut_tier is None or r["uncutTier"] <= max_uncut_tier)
            if max_uncut_tier is not None and not cuttable and not (include_lineage and r.get("lineage")):
                continue
            out = {"gem": r["gem"], "family": r.get("family"), "uncutTier": r.get("uncutTier"), "gain": r.get("gain"),
                   "bestReplace": r.get("bestReplace"), "add": r.get("add")}
            if r.get("lineage"):
                out["lineage"] = True
            if r.get("usedElsewhere"):
                out["usedElsewhere"] = True
            if r.get("uncutTier") is None and not r.get("lineage"):
                out["availability"] = "not in the game's gem cutting window: do not suggest it as a regular support"
            if "price" in r:
                out["price"] = compact_price(r["price"])
            rows.append(_drop_empty(out))
        out = {"skill": result["skill"], "group": result["group"], "metric": metric, "base": result["base"],
               "current": result["current"], "maxUncutTier": max_uncut_tier, "rows": rows[:top],
               "note": "uncutTier N: cut from an Uncut Support Gem of level N or higher; lineage gems are bought as "
                       "they are. " + TIER_BY_LEVEL_NOTE}
        if notes:
            out["warnings"] = notes
        return compact(out)

    def best_support_set(self, group: int | None = None, metric: str = "CombinedDPS",
                         max_uncut_tier: int | str | None = "level", max_swaps: int | None = None, prices: bool = True,
                         league: str | None = None) -> dict[str, Any]:
        """max_uncut_tier as in rank_supports ("level" by default, 1-5, or "any")."""
        limit = tier_arg(max_uncut_tier)
        with self._lock:
            engine = self._build()
            notes: list[str] = []
            market = self._market_or_none(prices, league, notes)
            max_uncut_tier = advisor.resolve_max_uncut_tier(engine, limit)
            result = advisor.best_support_set(engine, group=group, metric=metric, max_swaps=max_swaps,
                                              max_uncut_tier=max_uncut_tier, market=market)
        if notes:
            result["warnings"] = notes
        result["maxUncutTier"] = max_uncut_tier
        result["note"] = "pass `changes` to gui_propose (or apply_changes) to use this plan. " + TIER_BY_LEVEL_NOTE
        return compact(result)

    def rank_affixes(self, slot: str, base: str | None = None, item_level: int | None = None,
                     metric: str = "CombinedDPS", all_tiers: bool = False, top: int = 15) -> dict[str, Any]:
        with self._lock:
            result = advisor.rank_affixes(self._build(), slot, metric=metric, base=base, item_level=item_level,
                                          tiers="all" if all_tiers else "best")
        rows = [{"affix": r.get("affix"), "type": r.get("type"), "group": r.get("group"), "level": r.get("level"),
                 "lines": r.get("lines"), "modId": r.get("modId"), "delta": _nonzero(r.get("delta"))}
                for r in result["rows"][:top]]
        keep = ("slot", "item", "baseName", "baseType", "rarity", "itemLevel", "affixCounts", "base", "metric")
        return compact({**{k: result.get(k) for k in keep if k in result}, "candidates": len(result["rows"]), "rows": rows})

    # -- market and crafting -----------------------------------------------------------

    def price(self, names: list[str], currency_only: bool = False, league: str | None = None) -> dict[str, Any]:
        if not names:
            raise ToolboxError("names is empty")
        with self._lock:
            market = self.market(league)
            prices: dict[str, Any] = {}
            for name in names:
                found = None if currency_only else market.unique_price(name)
                if found is None:
                    found = market.currency_price(name)
                prices[name] = compact_price(found)
            return compact({"league": market.league, "rates": market.rates(), "prices": prices,
                            "note": "divine; None = not tracked by poe.ninja (rare items are never priced)"})

    def rates(self, league: str | None = None) -> dict[str, Any]:
        with self._lock:
            market = self.market(league)
            return compact({"league": market.league, "perDivine": market.rates()})

    def exalt_odds(self, slot: str, orb: str = "Exalted Orb", only_type: str | None = None, base: str | None = None,
                   item_level: int | None = None, targets: list[str] | None = None, metric: str | None = "CombinedDPS",
                   prices: bool = True, league: str | None = None, top: int = 15) -> dict[str, Any]:
        from .crafting import exalt_odds

        with self._lock:
            engine = self._build()
            notes: list[str] = []
            market = self._market_or_none(prices, league, notes)
            result = exalt_odds(engine, slot, orb=orb, only_type=only_type, base=base, item_level=item_level,
                                targets=targets, market=market, metric=metric or None)
        result.pop("mods", None)
        result["groupCount"] = len(result["groups"])
        result["groups"] = result["groups"][:top]
        if "prices" in result:
            result["prices"] = {k: compact_price(v) for k, v in result["prices"].items()}
        if notes:
            result["warnings"] = notes
        return compact(result)

    # -- the PoB window -----------------------------------------------------------------

    def gui_info(self, wait: float = 0.0) -> dict[str, Any]:
        with self._lock:
            try:
                gui = self.gui(wait)
            except ToolboxError as exc:
                return {"connected": False, "error": str(exc)}

            def read(gui: PobEngine) -> dict[str, Any]:
                out: dict[str, Any] = {"connected": True, "info": {k: gui.info.get(k) for k in ("pobVersion", "gameVersion", "treeVersion", "buildOpen")}}
                if gui.info.get("buildOpen") is not False:
                    try:
                        s = gui.summary()
                        main = next((g for g in s.get("socketGroups") or [] if g.get("main")), None)
                        out["build"] = _drop_empty({"class": s.get("class"), "ascendancy": s.get("ascendancy"), "level": s.get("level"),
                                                    "mainSkill": main.get("label") if main else None})
                        out["stats"] = gui.stats(BRIEF_STATS)
                        out["compare"] = gui.compare_list()
                    except PobEngineError as exc:
                        out["build"] = None
                        out["note"] = clean_error(str(exc))
                return out

            return compact(self._gui_call(read))

    def gui_open_build(self, build: str | None = None, path: str | None = None, from_headless: bool = False,
                       name: str | None = None, discard_unsaved: bool = False, wait: float = 0.0) -> dict[str, Any]:
        with self._lock:
            if from_headless:
                if build is not None or path is not None:
                    raise ToolboxError("pass exactly one of: build, path, from_headless")
                xml = self._build().export_xml()
            else:
                xml, _ = self._xml_from(build, path)
            try:
                summary = self._gui_call(lambda gui: gui.open_build(
                    xml=xml, name=name or "PoB2AI build", discard_unsaved=discard_unsaved, wait=60.0), wait)
            except PobEngineError as exc:
                message = clean_error(str(exc))
                if "unsaved" in message:
                    message += (". Ask the user to save the open build in PoB first (or to agree to lose its unsaved "
                                "changes, then retry with discard_unsaved=true)")
                raise ToolboxError(message) from None
            return compact({"opened": compact_summary(summary)})

    def _check_expect(self, gui: PobEngine, expect_class: str | None, expect_level: int | None) -> None:
        gui.wait_for_build({"class": expect_class, "level": expect_level}, wait=0)

    def _propose(self, proposals: list[dict], source: str, expect_class: str | None, expect_level: int | None,
                 replace: bool, show_last: bool, wait: float) -> list[dict[str, Any]]:
        if source not in ("window", "headless"):
            raise ToolboxError("source must be 'window' (changes to a copy of the open build) or 'headless' (the working build)")
        for p in proposals:
            if bool(p.get("label")) == bool(p.get("comment")):
                raise ToolboxError("each proposal needs a comment (standard label) or, rarely, a ready label")
            check_ascii(p.get("comment") or p.get("label") or "")
            if source == "window" and not p.get("changes"):
                raise ToolboxError("a proposal from the window needs changes (otherwise it equals the open build)")
        engine = self.engine()
        working = engine.export_xml() if self.loaded is not None else None
        if source == "headless" and working is None:
            raise ToolboxError("no working build: load_build or new_build first (or use source='window')")
        gui = self.gui(wait)
        results: list[dict[str, Any]] = []
        try:
            self._check_expect(gui, expect_class, expect_level)
            if replace:
                gui.compare_clear()
            ex_per_div = self._exalted_per_divine() if any(p.get("comment") for p in proposals) else None
            for i, p in enumerate(proposals):
                try:
                    changes = self._resolve_changes(engine, p.get("changes") or [])
                    r = propose_to_gui(gui, p.get("label"), changes, headless=engine, show=show_last and i == len(proposals) - 1,
                                       fields=[DPS_FIELD, EHP_FIELD, "Life", "EnergyShield"], comment=p.get("comment"),
                                       price=p.get("price"), exalted_per_divine=ex_per_div,
                                       source_xml=working if source == "headless" else None)
                    results.append({"index": r.get("index"), "label": r.get("label"), "delta": _nonzero(r.get("delta")),
                                    "base": r.get("base")})
                except (PobEngineError, ToolboxError, ValueError, KeyError) as exc:
                    results.append({"label": p.get("label") or p.get("comment"), "error": clean_error(str(exc))})
        except PobEngineDied:
            gui.close()
            self._gui = None
            raise
        finally:
            if working is not None:
                engine.load_build(xml=working)
            else:
                self.loaded = None
        return compact(results)

    def gui_propose(self, comment: str | None = None, price: float | None = None, changes: list[dict] | None = None,
                    source: str = "window", expect_class: str | None = None, expect_level: int | None = None,
                    show: bool = True, label: str | None = None, wait: float = 0.0) -> dict[str, Any]:
        with self._lock:
            result = self._propose([{"comment": comment, "price": price, "changes": changes or [], "label": label}],
                                   source, expect_class, expect_level, replace=False, show_last=show, wait=wait)[0]
            if "error" in result:
                raise ToolboxError(result["error"])
            return result

    def gui_propose_batch(self, proposals: list[dict], source: str = "window", expect_class: str | None = None,
                          expect_level: int | None = None, replace: bool = False, show_last: bool = True,
                          wait: float = 0.0) -> dict[str, Any]:
        if not proposals:
            raise ToolboxError("proposals is empty")
        with self._lock:
            results = self._propose(proposals, source, expect_class, expect_level, replace, show_last, wait)
            return {"added": sum("error" not in r for r in results), "results": results}

    def gui_compare_list(self, wait: float = 0.0) -> list[dict[str, Any]]:
        with self._lock:
            return self._gui_call(lambda gui: gui.compare_list(), wait)

    def gui_compare_remove(self, index: int | None = None, label: str | None = None, wait: float = 0.0) -> list[dict[str, Any]]:
        if (index is None) == (label is None):
            raise ToolboxError("pass index or label of an agent ('AI ...') comparison")
        with self._lock:
            return self._gui_call(lambda gui: gui.compare_remove(index=index, label=label), wait)

    def gui_compare_clear(self, wait: float = 0.0) -> list[dict[str, Any]]:
        with self._lock:
            return self._gui_call(lambda gui: gui.compare_clear(), wait)

    def gui_compare_show(self, view: str | None = None, index: int | None = None, label: str | None = None,
                         wait: float = 0.0) -> dict[str, Any]:
        if index is not None and label is not None:
            raise ToolboxError("pass index or label, not both")
        with self._lock:
            return self._gui_call(lambda gui: gui.compare_show(view=view, index=index, label=label), wait)

    def gui_text_width(self, texts: list[str], height: int = 16, font: str = "VAR", wait: float = 0.0) -> dict[str, Any]:
        if not texts:
            raise ToolboxError("texts is empty")
        with self._lock:
            widths = self._gui_call(lambda gui: gui.text_width(texts, height, font), wait)
            return {"height": height, "font": font,
                    "widths": [{"text": t, "width": w} for t, w in zip(texts, widths)]}

    def gui_screenshot(self, wait: float = 0.0) -> Path:
        with self._lock:
            return self._gui_call(lambda gui: gui.screenshot(), wait)
