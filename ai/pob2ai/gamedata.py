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


def user_unlocked_tier() -> int | None:
    """Highest uncut support gem tier the user could cut when the table was recorded (None if unknown)."""
    unlocked = support_gem_tiers().get("userUnlockedTiers", {}).get("tiers") or []
    return max(unlocked) if unlocked else None


def uncut_support_gem_name(tier: int) -> str:
    """Market name of the uncut support gem assumed to give tier `tier` supports (tier N <- Level N).

    Assumption: the cutting window's tiers I-V match "Uncut Support Gem (Level 1-5)" sold on the exchange
    (poe.ninja lists exactly levels 1-5). Not confirmed in game yet.
    """
    return f"Uncut Support Gem (Level {tier})"
