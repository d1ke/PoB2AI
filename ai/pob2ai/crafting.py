"""Crafting odds on top of PoB's mod pools and poe2db weights.

    odds = exalt_odds(pob, "Weapon 1")                      # next Exalted Orb on the equipped weapon
    odds = exalt_odds(pob, "Weapon 1", orb="Perfect Exalted Orb", only_type="Prefix")   # + Omen of Sinistral Exaltation
    odds["groups"][0]   # {"group", "probability", "tiers": [...], ...}

The pool is PoB's (mods that can spawn on the base up to the item level) restricted to mods poe2db lists
in its regular spawn pool: Breach Genesis-tree mods that PoB's base tags let in are left out. Weights are
community estimates (see poe2db.ATTRIBUTION); probabilities are only as good as they are.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable

from .engine import PobEngine
from .poe2db import ATTRIBUTION, Poe2DB, join_weights

if TYPE_CHECKING:
    from .market import Market

# Minimum modifier level of the Exalted Orb tiers (poe2db.tw, PoE2 1.0)
EXALT_MIN_LEVEL = {"Exalted Orb": 0, "Greater Exalted Orb": 35, "Perfect Exalted Orb": 50}
# Omens that restrict the next Exalted Orb to one affix type
EXALT_OMENS = {"Prefix": "Omen of Sinistral Exaltation", "Suffix": "Omen of Dextral Exaltation"}
AFFIX_LIMIT = {"RARE": 3, "MAGIC": 1}


def weighted_pool(
    pob: PobEngine,
    slot: str,
    base: str | None = None,
    item_level: int | None = None,
    db: Poe2DB | None = None,
) -> dict[str, Any]:
    """All mods that can roll on the slot's base, with poe2db weights.

    Returns the affix_values pool fields plus page, weights (mod id -> weight) and outsidePool
    (PoB mods poe2db does not list in the regular pool, e.g. Genesis-tree mods).
    """
    db = db or Poe2DB()
    pool = pob.affix_values(slot, base=base, item_level=item_level, tiers="all", calc=False)
    page = Poe2DB.page_for_base(pool.get("baseType"), pool.get("baseSubType"), pool.get("baseTags") or [])
    if page is None:
        raise ValueError(f"poe2db has no mod page for {pool.get('baseName')} ({pool.get('baseType')})")
    weights, outside = join_weights(pool["rows"], db.page(page)["normal"])
    pool.update({"page": page, "weights": weights, "outsidePool": [m["modId"] for m in outside],
                 "attribution": ATTRIBUTION})
    return pool


def exalt_odds(
    pob: PobEngine,
    slot: str,
    orb: str = "Exalted Orb",
    only_type: str | None = None,
    base: str | None = None,
    item_level: int | None = None,
    min_level: int | None = None,
    targets: Iterable[str] | None = None,
    db: Poe2DB | None = None,
    market: "Market | None" = None,
    metric: str | None = None,
) -> dict[str, Any]:
    """Probabilities of the mod the next Exalted Orb adds to the item in `slot`.

    orb: "Exalted Orb" | "Greater Exalted Orb" | "Perfect Exalted Orb" (sets the minimum mod level);
    only_type: "Prefix"/"Suffix" as with Omen of Sinistral/Dextral Exaltation; targets: mod groups (or mod
    ids) you want -> targetProbability. Groups already on the item and full affix types are excluded.
    With a market, adds the price of the orb (+ omen) and a naive cost per hit (price / probability).
    metric (e.g. "CombinedDPS"): also evaluates each eligible mod in the build -> per-mod gain,
    expectedGain (sum of probability x gain) and per-group expected gain.
    """
    pool = weighted_pool(pob, slot, base=base, item_level=item_level, db=db)
    rarity = (pool.get("rarity") or "RARE").upper()
    limit = AFFIX_LIMIT.get(rarity, 3)
    counts = pool.get("affixCounts") or {}
    free = {t: max(limit - counts.get(t, 0), 0) for t in ("Prefix", "Suffix")}
    if base:  # a fresh base: nothing taken
        free = {"Prefix": limit, "Suffix": limit}
    floor = EXALT_MIN_LEVEL.get(orb, 0) if min_level is None else min_level
    allowed_types = {t for t, n in free.items() if n > 0}
    if only_type:
        allowed_types &= {only_type}

    eligible = []
    for mod in pool["rows"]:
        weight = pool["weights"].get(mod["modId"])
        if not weight or mod.get("groupTaken") or mod["type"] not in allowed_types or (mod.get("level") or 0) < floor:
            continue
        eligible.append({**mod, "weight": weight})
    total = sum(m["weight"] for m in eligible)
    for mod in eligible:
        mod["probability"] = mod["weight"] / total if total else 0.0
    eligible.sort(key=lambda m: m["probability"], reverse=True)
    if metric and eligible:
        values = pob.affix_values(slot, base=base, item_level=item_level, tiers="all", fields=[metric])
        gain = {row["modId"]: (row.get("delta") or {}).get(metric, 0.0) for row in values["rows"]}
        for mod in eligible:
            mod["gain"] = gain.get(mod["modId"], 0.0)

    groups: dict[str, dict[str, Any]] = {}
    for mod in eligible:
        g = groups.setdefault(mod["group"], {"group": mod["group"], "type": mod["type"], "probability": 0.0, "tiers": []})
        g["probability"] += mod["probability"]
        g["tiers"].append({"affix": mod["affix"], "level": mod["level"], "lines": mod["lines"],
                           "probability": mod["probability"], "modId": mod["modId"]})
    for g in groups.values():
        g["tiers"].sort(key=lambda t: t["level"], reverse=True)
    if metric:
        for mod in eligible:
            groups[mod["group"]].setdefault("expectedGain", 0.0)
            groups[mod["group"]]["expectedGain"] += mod["probability"] * mod.get("gain", 0.0)

    result: dict[str, Any] = {
        "slot": slot, "item": pool.get("item"), "base": pool.get("baseName"), "itemLevel": pool.get("itemLevel"),
        "rarity": rarity, "orb": orb, "minModLevel": floor, "onlyType": only_type, "free": free,
        "page": pool["page"], "eligible": len(eligible), "totalWeight": total,
        "mods": eligible, "groups": sorted(groups.values(), key=lambda g: g["probability"], reverse=True),
        "attribution": pool["attribution"],
    }
    if metric:
        result["metric"] = metric
        result["expectedGain"] = sum(m["probability"] * m.get("gain", 0.0) for m in eligible)
    if rarity != "RARE" and not base:
        result["warning"] = "Exalted Orbs apply to rare items; this item is " + rarity.lower()
    if not allowed_types:
        result["warning"] = "no free prefix/suffix for this orb: the item is full"
    elif not eligible:
        result["warning"] = (f"no mod can roll: item level {pool.get('itemLevel')} is below this orb's "
                             f"minimum modifier level {floor}" if floor else "no eligible mods")
    if targets:
        wanted = set(targets)
        hit = sum(m["probability"] for m in eligible if m["group"] in wanted or m["modId"] in wanted)
        result["targets"] = sorted(wanted)
        result["targetProbability"] = hit
    if market is not None:
        cost = 0.0
        prices = {}
        for name in [orb] + ([EXALT_OMENS[only_type]] if only_type in EXALT_OMENS else []):
            price = market.currency_price(name)
            prices[name] = price.to_dict() if price else None
            cost += price.divine if price else float("nan")
        result["prices"] = prices
        result["costPerTry"] = cost
        if targets and result.get("targetProbability"):
            result["costPerHit"] = cost / result["targetProbability"]
    return result
