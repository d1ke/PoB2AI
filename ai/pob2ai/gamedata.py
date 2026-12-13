"""Game facts PoB's data lacks, recorded from the game (pob2ai/data/*.json)."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent / "data"


@lru_cache(maxsize=None)
def _load(name: str) -> dict[str, Any]:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def support_gem_tiers() -> dict[str, Any]:
    """The support gem tier table (see support_gem_tiers.json: source, completeness, notes)."""
    return _load("support_gem_tiers.json")


@lru_cache(maxsize=None)
def _tier_by_pob_name() -> dict[str, int]:
    data = support_gem_tiers()
    renames = data.get("pobNames", {})
    tiers = {}
    for tier, names in data["tiers"].items():
        for name in names:
            tiers[renames.get(name, name).lower()] = int(tier)
    return tiers


def support_gem_tier(pob_name: str) -> int | None:
    """Uncut support gem tier a support can be cut from (by PoB gem name), None if not recorded yet."""
    return _tier_by_pob_name().get(pob_name.lower())


def uncut_support_gem_name(tier: int) -> str:
    """Market name of the cheapest uncut support gem that can be cut into a tier `tier` support.

    An Uncut Support Gem of level N gives tiers I..N (confirmed in game, see support_gem_tiers.json cutRule);
    levels 1-5 are traded on the currency exchange.
    """
    return f"Uncut Support Gem (Level {tier})"
