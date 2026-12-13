"""Build improvement searches on top of PobEngine (run them on a headless engine).

    with PobEngine() as pob:
        pob.load_build(path="build.xml")
        uniques = rank_uniques(pob)                  # best unique per equipped slot
        nodes = rank_nodes(pob, node_type="Notable") # best reachable notables per passive point
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable

from .engine import PobEngine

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
