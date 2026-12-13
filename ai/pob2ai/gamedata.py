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

    An Uncut Support Gem of level N gives tiers I..N (confirmed in game, see support_gem_tiers.json cutRule).
    """
    return f"Uncut Support Gem (Level {tier})"


def max_uncut_tier_for_level(level: int) -> int:
    """Highest uncut support gem level (= support tier) that drops in areas of this level (support_gem_tiers.json
    dropLevel: tier 2 from area 16, 3 from 33, 4 from 45, 5 from 55). In the campaign area level ~ character level.
    This limit is for the first character in a league (the user could not use tier 3-4 supports on it at level
    26-29); later characters in the league can use any tier."""
    levels = support_gem_tiers()["dropLevel"]["levels"]
    tiers = [int(tier) for tier, area in levels.items() if area <= level]
    return max(tiers) if tiers else 1


def support_sockets() -> dict[str, Any]:
    """How skills get support sockets (see support_sockets.json: Jeweller's Orbs, skills granted by items)."""
    return _load("support_sockets.json")


def granted_skill_sockets(skill_level: int) -> int:
    """Support sockets of a skill granted by an item or passive at this skill level (its own level: +N to level of
    skills does not count). Skill gems are different: they get sockets from Jeweller's Orbs."""
    table = support_sockets()["grantedSkills"]["socketsBySkillLevel"]
    return max(sockets for level, sockets in table.items() if int(level) <= skill_level)


def min_item_level_for_sockets(sockets: int) -> int:
    """Lowest item level whose granted skill is guaranteed the level needed for this many support sockets."""
    data = support_sockets()["grantedSkills"]
    level = min(int(lv) for lv, n in data["socketsBySkillLevel"].items() if n >= sockets)
    return data["minItemLevelForSkillLevel"][str(level)]
