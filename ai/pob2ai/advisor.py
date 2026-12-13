"""Build improvement searches on top of PobEngine (run them on a headless engine).

    with PobEngine() as pob:
        pob.load_build(path="build.xml")
        uniques = rank_uniques(pob)                  # best unique per equipped slot
        nodes = rank_nodes(pob, node_type="Notable") # best reachable notables per passive point
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable

from .engine import PobEngine
from .gamedata import max_uncut_tier_for_level, support_gem_tier, uncut_support_gem_name

if TYPE_CHECKING:
    from .market import Market

DEFAULT_FIELDS = [
    "CombinedDPS", "Life", "EnergyShield", "Mana", "TotalEHP",
    "FireResist", "ColdResist", "LightningResist", "ChaosResist",
    "Str", "Dex", "Int",
]

# Slots a unique swap makes sense for (flasks/charms are situational, jewels need sockets)
DEFAULT_SLOTS = [
    "Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots",
    "Amulet", "Ring 1", "Ring 2", "Belt",
]


def _meets_attributes(requirements: dict | None, stats: dict) -> bool:
    for attr, stat in (("str", "Str"), ("dex", "Dex"), ("int", "Int")):
        need = (requirements or {}).get(attr)
        if need and stats.get(stat, 0) < need:
            return False
    return True


def rank_uniques(
    pob: PobEngine,
    slots: Iterable[str] | None = None,
    metric: str = "CombinedDPS",
    max_level: int | bool = True,
    fields: list[str] | None = None,
    usable_only: bool = True,
    market: "Market | None" = None,
    budget: float | None = None,
    min_gain: float = 0.0,
) -> list[dict]:
    """Try every unique that fits each slot; returns rows sorted by delta[metric] (best first).

    Row: slot, name, replaces, levelReq, requirements, usable (attributes met after the swap), delta, stats.
    With a market each row also gets price (Price.to_dict() or None if poe.ninja doesn't track it) and
    gainPerDivine = delta[metric] / price; budget (divine) drops rows priced above it (unpriced rows stay,
    flagged by price None). min_gain drops rows whose delta[metric] is not above it.
    """
    fields = fields or DEFAULT_FIELDS
    if metric not in fields:
        fields = [metric, *fields]
    summary = pob.summary()
    rows: list[dict] = []
    for slot in slots or DEFAULT_SLOTS:
        candidates = pob.search_uniques(slot=slot, max_level=max_level, raw=True, limit=2000)
        if not candidates:
            continue
        result = pob.what_if(
            [{"label": c["name"], "item": {"raw": c["raw"], "slot": slot}} for c in candidates], fields
        )
        current = summary["items"].get(slot)
        for cand, variant in zip(candidates, result["variants"]):
            if "error" in variant:
                continue
            usable = _meets_attributes(cand.get("requirements"), variant["stats"])
            if usable_only and not usable:
                continue
            gain = variant["delta"].get(metric, 0)
            if gain <= min_gain:
                continue
            row = {
                "slot": slot,
                "name": cand["name"],
                "replaces": current["name"] if current else None,
                "levelReq": cand.get("levelReq"),
                "requirements": cand.get("requirements"),
                "usable": usable,
                "raw": cand["raw"],
                "delta": variant["delta"],
                "stats": variant["stats"],
            }
            if market is not None:
                price = market.unique_price(cand["name"])
                if budget is not None and price is not None and price.divine > budget:
                    continue
                row["price"] = price.to_dict() if price else None
                row["gainPerDivine"] = gain / max(price.divine, MIN_PRICE_DIVINE) if price else None
            rows.append(row)
    rows.sort(key=lambda r: r["delta"].get(metric, 0), reverse=True)
    return rows


# Floor for price-efficiency maths: below ~1 exalted everything is "basically free"
MIN_PRICE_DIVINE = 0.01


def best_value(rows: list[dict], top: int = 10) -> list[dict]:
    """Priced rows ordered by gain per divine (needs rank_uniques(..., market=...))."""
    priced = [r for r in rows if r.get("gainPerDivine") is not None]
    return sorted(priced, key=lambda r: r["gainPerDivine"], reverse=True)[:top]


def rank_nodes(
    pob: PobEngine,
    node_type: str | None = "Notable",
    metric: str = "CombinedDPS",
    fields: list[str] | None = None,
    max_points: int | None = None,
) -> list[dict]:
    """Evaluate every reachable unallocated node (with its travel path).

    Row: id, name, type, points (path cost), delta, perPoint (delta[metric] / points), stats.
    Sorted by perPoint, best first.
    """
    fields = fields or DEFAULT_FIELDS
    if metric not in fields:
        fields = [metric, *fields]
    nodes = pob.find_nodes(node_type=node_type, reachable=True, allocated=False, limit=5000)
    if max_points is not None:
        nodes = [n for n in nodes if (n.get("pathLength") or 0) <= max_points]
    if not nodes:
        return []
    result = pob.what_if([{"label": n["name"], "add_nodes": [n["id"]]} for n in nodes], fields)
    rows = []
    for node, variant in zip(nodes, result["variants"]):
        if "error" in variant:
            continue
        points = variant["info"].get("pointsCost") or node.get("pathLength") or 1
        rows.append({
            "id": node["id"],
            "name": node["name"],
            "type": node["type"],
            "points": points,
            "statsText": node.get("stats"),
            "delta": variant["delta"],
            "perPoint": variant["delta"].get(metric, 0) / max(points, 1),
            "stats": variant["stats"],
        })
    rows.sort(key=lambda r: r["perPoint"], reverse=True)
    return rows


def pct(delta: dict, base: dict, field: str) -> float:
    """Relative change of a field in percent (0 if the base is 0)."""
    b = base.get(field) or 0
    return 100.0 * delta.get(field, 0) / b if b else 0.0


def summarize_rows(rows: list[dict], base: dict[str, Any], metric: str, top: int = 5) -> list[str]:
    """Short human-readable lines for the top rows."""
    lines = []
    for r in rows[:top]:
        d = r["delta"]
        extra = ", ".join(f"{k} {v:+.0f}" for k, v in d.items() if k != metric and k in ("Life", "TotalEHP", "FireResist", "ColdResist", "LightningResist", "ChaosResist") and v)
        where = f"{r['slot']}: " if "slot" in r else f"{r['points']} pts: "
        price = ""
        if "price" in r:
            p = r["price"]
            price = "  [price: not on poe.ninja]" if p is None else (
                f"  [{p['divine']:.2f} div]" if p["divine"] >= 1 else f"  [{p['exalted']:.0f} ex]") + (
                " few listings" if p and p.get("low_confidence") else "")
        lines.append(f"{where}{r['name']}  {metric} {d.get(metric, 0):+.1f} ({pct(d, base, metric):+.0f}%)"
                     + (f"; {extra}" if extra else "") + price)
    return lines


BY_LEVEL = "level"


def resolve_max_uncut_tier(pob: PobEngine, max_uncut_tier: int | str | None) -> int | None:
    """max_uncut_tier as an int (or None = no limit); "level" = what drops at the build's character level."""
    if max_uncut_tier == BY_LEVEL:
        return max_uncut_tier_for_level(int(pob.summary().get("level") or 1))
    return max_uncut_tier


def rank_supports(
    pob: PobEngine,
    group: int | None = None,
    metric: str = "CombinedDPS",
    fields: list[str] | None = None,
    include_lineage: bool = True,
    market: "Market | None" = None,
    max_uncut_tier: int | str | None = BY_LEVEL,
) -> dict:
    """Support gems for a skill group, one row per gem, best first.

    max_uncut_tier: keep only supports cuttable from uncut support gems up to this tier (I-V); gems not in the
    cutting window (lineage, Bleed...) are dropped then. Default "level": the tier that drops at the build's
    character level (gamedata.max_uncut_tier_for_level: tier 3 from area 33, 4 from 45, 5 from 55) - right for the
    first character in a league; pass 5 for later characters, which can use any tier. None: no limit, every row
    carries uncutTier for the caller to judge. The result's maxUncutTier says what was used.

    Row: gem, family, tier, uncutTier (uncut support gem tier it is cut from, None = not recorded yet,
    see gamedata.support_gem_tiers()), lineage, bestReplace {replaces, delta} (swap with the support it beats most),
    add {delta} (if the skill gem has a free socket), gain (best of the two by metric), price (lineage gems,
    with a market). Also returns base stats and the current supports with their value.
    """
    fields = fields or ["CombinedDPS", "Life", "TotalEHP"]
    if metric not in fields:
        fields = [metric, *fields]
    max_uncut_tier = resolve_max_uncut_tier(pob, max_uncut_tier)
    raw = pob.rank_supports(group=group, fields=fields, include_lineage=include_lineage)
    by_gem: dict[str, dict] = {}
    for row in raw["rows"]:
        entry = by_gem.setdefault(row["gem"], {
            "gem": row["gem"], "family": row.get("family"), "tier": row.get("tier"),
            "uncutTier": support_gem_tier(row["gem"]),
            "lineage": bool(row.get("lineage")), "usedElsewhere": bool(row.get("usedElsewhere")),
            "bestReplace": None, "add": None,
        })
        gain = row["delta"].get(metric, 0)
        if row["action"] == "add":
            entry["add"] = {"delta": row["delta"]}
        elif entry["bestReplace"] is None or gain > entry["bestReplace"]["delta"].get(metric, 0):
            entry["bestReplace"] = {"replaces": row["replaces"], "delta": row["delta"]}
    rows = []
    for entry in by_gem.values():
        if max_uncut_tier is not None and (entry["uncutTier"] is None or entry["uncutTier"] > max_uncut_tier):
            continue
        options = [o for o in (entry["bestReplace"], entry["add"]) if o]
        entry["gain"] = max(o["delta"].get(metric, 0) for o in options) if options else 0
        entry["replaceGain"] = entry["bestReplace"]["delta"].get(metric, 0) if entry["bestReplace"] else None
        if market is not None and entry["lineage"]:
            price = market.currency_price(entry["gem"])
            entry["price"] = price.to_dict() if price else None
        elif market is not None and entry["uncutTier"]:
            # Regular supports are cut from an uncut support gem of their tier's level
            price = market.currency_price(uncut_support_gem_name(entry["uncutTier"]))
            entry["price"] = price.to_dict() if price else None
        rows.append(entry)
    rows.sort(key=lambda r: (r["replaceGain"] if r["replaceGain"] is not None else r["gain"]), reverse=True)
    return {"skill": raw["skill"], "group": raw["group"], "base": raw["base"], "current": raw["current"],
            "maxUncutTier": max_uncut_tier, "rows": rows}


def rank_affixes(
    pob: PobEngine,
    slot: str,
    metric: str = "CombinedDPS",
    base: str | None = None,
    item_level: int | None = None,
    fields: list[str] | None = None,
    tiers: str = "best",
) -> dict:
    """Affixes that can roll on a slot's base, by what they add to the build (best first)."""
    fields = fields or ["CombinedDPS", "Life", "TotalEHP", "FireResist", "ColdResist", "LightningResist", "ChaosResist"]
    if metric not in fields:
        fields = [metric, *fields]
    result = pob.affix_values(slot, base=base, item_level=item_level, tiers=tiers, fields=fields)
    result["rows"].sort(key=lambda r: r["delta"].get(metric, 0), reverse=True)
    result["metric"] = metric
    return result


def best_support_set(
    pob: PobEngine,
    group: int | None = None,
    metric: str = "CombinedDPS",
    max_swaps: int | None = None,
    max_uncut_tier: int | str | None = BY_LEVEL,
    market: "Market | None" = None,
    min_gain: float = 0.0,
) -> dict:
    """Greedy support plan for a skill group: repeatedly swap a current support for the best replacement
    (re-evaluated after each swap, so interactions count) until nothing gains more than min_gain.

    Only supports cuttable up to max_uncut_tier are considered (default "level": what drops at the build's
    character level, for the first character in a league; 5 for later characters; None: any gem PoB knows,
    including ones not in the cutting window); supports already chosen are never swapped out again. Runs on a copy: the build is
    restored afterwards. Returns base and final stats, swaps [{replaces, gem, tier, gain, price}], total price
    (divine, with a market; None if any gem is unpriced) and `changes` for propose_to_gui.
    """
    max_uncut_tier = resolve_max_uncut_tier(pob, max_uncut_tier)
    original = pob.export_xml()
    swaps: list[dict] = []
    chosen: set[str] = set()
    try:
        base = pob.rank_supports(group=group, fields=[metric], mode="replace")["base"]
        while max_swaps is None or len(swaps) < max_swaps:
            raw = pob.rank_supports(group=group, fields=[metric], mode="replace")
            best = None
            for row in raw["rows"]:
                tier = support_gem_tier(row["gem"])
                if max_uncut_tier is not None and (tier is None or tier > max_uncut_tier):
                    continue
                if row.get("replaces") in chosen:
                    continue
                gain = row["delta"].get(metric, 0)
                if gain > min_gain and (best is None or gain > best[0]):
                    best = (gain, row, tier)
            if best is None:
                break
            gain, row, tier = best
            pob.replace_gem(row["gem"], group=group, replaces=row["replaces"])
            chosen.add(row["gem"])
            price = None
            if market is not None and tier:
                p = market.currency_price(uncut_support_gem_name(tier))
                price = p.divine if p else None
            swaps.append({"replaces": row["replaces"], "gem": row["gem"], "tier": tier, "gain": gain, "price": price})
        final = pob.stats([metric, "TotalEHP", "Life"])
    finally:
        pob.load_build(xml=original)
    total = None
    if market is not None:
        prices = [s["price"] for s in swaps]
        total = None if any(p is None for p in prices) else sum(prices)
    return {
        "metric": metric, "base": base, "final": final, "swaps": swaps, "price": total,
        "changes": [{"gem": {"name": s["gem"], "replaces": s["replaces"], **({"group": group} if group else {})}}
                    for s in swaps],
    }
