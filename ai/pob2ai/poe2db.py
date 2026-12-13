"""Affix spawn weights from poe2db.tw, joined with Path of Building's mod data.

PoE2's client files carry no real spawn weights (PoB's weightVal is only 0/1). poe2db.tw publishes
community estimates (Krakenbul / Prohibited Library) per item class. Its content is licensed
CC BY-NC-SA 3.0 (https://creativecommons.org/licenses/by-nc-sa/3.0/): we may use and adapt it with
attribution, non-commercially, and anything derived from it that we distribute stays under that licence.
This module therefore only downloads pages into a local, git-ignored cache (ai/local/cache/poe2db/)
and never bundles the data; every result carries ATTRIBUTION.

    db = Poe2DB()
    page = db.page("Rings")              # {"normal": [...], "essence": [...], "desecrated": [...], ...}
    db.page_for_base("Body Armour", "Armour/Energy Shield", ["str_int_armour", ...])   # "Body_Armours_str_int"
"""

from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable

from . import paths

POE2DB = "https://poe2db.tw/us/"
ATTRIBUTION = (
    "Mod weights: poe2db.tw (community estimates by Krakenbul / Prohibited Library), "
    "CC BY-NC-SA 3.0, https://creativecommons.org/licenses/by-nc-sa/3.0/"
)
DEFAULT_USER_AGENT = "PoB2AI/0.1 (local build planner)"
GENERATION_TYPES = {"1": "Prefix", "2": "Suffix"}
# Mod lists on a page that we keep (others are legacy influences or league-specific)
SECTIONS = ("normal", "essence", "desecrated", "corrupted", "corruption_upgrade")

_SIMPLE_PAGES = {
    "Ring": "Rings", "Amulet": "Amulets", "Belt": "Belts", "Quiver": "Quivers", "Focus": "Foci",
    "Bow": "Bows", "Crossbow": "Crossbows", "Claw": "Claws", "Dagger": "Daggers", "Wand": "Wands",
    "Sceptre": "Sceptres", "Spear": "Spears", "Flail": "Flails", "Talisman": "Talismans", "Trap": "Traps",
    "Charm": "Charms", "One Hand Mace": "One_Hand_Maces", "Two Hand Mace": "Two_Hand_Maces",
    "One Hand Sword": "One_Hand_Swords", "Two Hand Sword": "Two_Hand_Swords",
    "One Hand Axe": "One_Hand_Axes", "Two Hand Axe": "Two_Hand_Axes",
}
_ARMOUR_PAGES = {"Body Armour": "Body_Armours", "Boots": "Boots", "Gloves": "Gloves", "Helmet": "Helmets"}
_ARMOUR_ATTRS = ["str_dex_int", "str_dex", "str_int", "dex_int", "str", "dex", "int"]
_SHIELD_PAGES = {"str_dex_shield": "Targes", "str_int_shield": "Crest_Shields", "dex_shield": "Bucklers", "str_shield": "Tower_Shields"}

Fetcher = Callable[[str, dict[str, str]], "tuple[int, bytes]"]


class Poe2DBError(RuntimeError):
    pass


def _urllib_fetch(url: str, headers: dict[str, str]) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""


def clean_text(fragment: str) -> str:
    """poe2db mod text is HTML with keyword spans; reduce it to plain mod text like PoB's."""
    text = re.sub(r"<br\s*/?>", "\n", fragment)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text).replace("–", "-").replace("�", "-")
    return "\n".join(" ".join(line.split()) for line in text.split("\n") if line.strip())


def parse_page(page_html: str) -> dict[str, list[dict[str, Any]]]:
    """Extract the mod lists embedded in a poe2db item-class page (new ModsView({...}))."""
    match = re.search(r"new ModsView\((\{.*?\})\);", page_html, re.S)
    if not match:
        raise Poe2DBError("no mod data found in the page (layout changed?)")
    data = json.loads(match.group(1))
    out: dict[str, list[dict[str, Any]]] = {}
    for section in SECTIONS:
        rows = []
        for raw in data.get(section) or []:
            name = raw.get("Name") or ""
            rows.append({
                "name": clean_text(name) if "<" in name else name,
                "level": int(raw.get("Level") or 0),
                "type": GENERATION_TYPES.get(str(raw.get("ModGenerationTypeID")), str(raw.get("ModGenerationTypeID"))),
                "families": list(raw.get("ModFamilyList") or []),
                "weight": int(float(raw.get("DropChance") or 0)),
                "text": clean_text(raw.get("str") or ""),
            })
        out[section] = rows
    return out


class Poe2DB:
    def __init__(
        self,
        cache_dir: str | Path | None = None,
        ttl: float = 7 * 24 * 3600,
        fetch: Fetcher | None = None,
        delay: float = 2.0,
        user_agent: str | None = None,
    ):
        self.cache_dir = Path(cache_dir) if cache_dir else paths.repo_root() / "ai" / "local" / "cache" / "poe2db"
        self.ttl = ttl
        self._fetch = fetch or _urllib_fetch
        self.delay = delay
        self.user_agent = user_agent or os.environ.get("POB2AI_USER_AGENT") or DEFAULT_USER_AGENT
        self._last_request = 0.0
        self._pages: dict[str, dict] = {}

    def _download(self, name: str) -> str:
        wait = self.delay - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()
        status, body = self._fetch(POE2DB + name, {"User-Agent": self.user_agent})
        if status != 200:
            raise Poe2DBError(f"poe2db.tw returned HTTP {status} for {name}")
        return body.decode("utf-8", errors="replace")

    def page(self, name: str) -> dict[str, list[dict[str, Any]]]:
        """Parsed mod lists of one item-class page, from the cache when fresh."""
        if name in self._pages:
            return self._pages[name]
        cache_file = self.cache_dir / f"{name}.json"
        cached = None
        if cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cached = None
        if cached and time.time() - cached.get("fetched", 0) < self.ttl:
            data = cached["data"]
        else:
            try:
                data = parse_page(self._download(name))
            except (Poe2DBError, urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
                if cached:  # stale but usable
                    data = cached["data"]
                else:
                    raise Poe2DBError(f"cannot load poe2db page {name}: {exc}") from exc
            else:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(json.dumps({
                    "page": name, "url": POE2DB + name, "fetched": time.time(),
                    "attribution": ATTRIBUTION, "data": data,
                }), encoding="utf-8")
        self._pages[name] = data
        return data

    def refresh(self, names: Iterable[str]) -> dict[str, int]:
        """Download pages regardless of cache age; returns mod counts per page."""
        ttl, self.ttl = self.ttl, 0
        try:
            return {name: len(self.page(name)["normal"]) for name in names}
        finally:
            self.ttl = ttl

    @staticmethod
    def page_for_base(base_type: str | None, sub_type: str | None = None, tags: Iterable[str] = ()) -> str | None:
        """poe2db page name for a PoB base (type, subType, tags), or None if poe2db has no such class."""
        tags = set(tags)
        if base_type in _SIMPLE_PAGES:
            return _SIMPLE_PAGES[base_type]
        if base_type in _ARMOUR_PAGES:
            for attr in _ARMOUR_ATTRS:
                if f"{attr}_armour" in tags:
                    return f"{_ARMOUR_PAGES[base_type]}_{attr}"
            return None
        if base_type == "Shield":
            for tag, page in _SHIELD_PAGES.items():
                if tag in tags:
                    return page
            return None
        if base_type == "Staff":
            return "Quarterstaves" if sub_type == "Warstaff" or "warstaff" in tags else "Staves"
        if base_type == "Flask":
            return {"Life": "Life_Flasks", "Mana": "Mana_Flasks"}.get(sub_type or "")
        if base_type == "Jewel":
            colours = [c for c, t in (("Ruby", "strjewel"), ("Emerald", "dexjewel"), ("Sapphire", "intjewel")) if t in tags]
            if len(colours) == 1:
                return colours[0]
            return "Diamond" if colours else None
        return None


def join_weights(pob_rows: list[dict[str, Any]], db_rows: list[dict[str, Any]]) -> tuple[dict[str, int], list[dict]]:
    """Match poe2db mods to PoB mods (affix tier name + level + type, family as tie-breaker).

    Returns ({pob mod id: weight}, unmatched PoB rows).
    """
    index: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    for row in db_rows:
        index.setdefault((row["type"], row["name"].lower(), row["level"]), []).append(row)
    weights: dict[str, int] = {}
    unmatched = []
    for mod in pob_rows:
        candidates = index.get((mod.get("type"), (mod.get("affix") or "").lower(), mod.get("level") or 0), [])
        if len(candidates) > 1:
            candidates = [c for c in candidates if mod.get("group") in c["families"]] or candidates
        if candidates:
            weights[mod["modId"]] = candidates[0]["weight"]
        else:
            unmatched.append(mod)
    return weights, unmatched
