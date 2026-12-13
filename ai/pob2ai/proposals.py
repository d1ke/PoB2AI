"""Labels for proposals shown in PoB's Compare tab.

Format (one convention for every agent):  AI [price] +X% DPS; +Y% EHP; comment
- price: what the change costs (divine/exalted), "free"-word when nothing to buy, "?" when unknown;
- DPS / EHP: change against the open build in percent (CombinedDPS, TotalEHP), computed by the engine;
- comment: short description in the language the user talks to the agent in.
"""

from __future__ import annotations

from typing import Any

FREE = {"ru": "бесплатно", "en": "free"}
UNKNOWN = "?"
DPS_FIELD = "CombinedDPS"
EHP_FIELD = "TotalEHP"


def format_price(divine: float | None, exalted_per_divine: float | None = None, lang: str = "ru") -> str:
    """1.37 -> "1.4 div"; 0.67 with 98 ex/div -> "66 ex"; 0 -> "бесплатно"; None -> "?"."""
    if divine is None:
        return UNKNOWN
    if divine <= 0:
        return FREE.get(lang, FREE["en"])
    if divine >= 1 or not exalted_per_divine:
        return f"{divine:.1f} div"
    return f"{max(round(divine * exalted_per_divine), 1)} ex"


def percent_change(before: float | None, after: float | None) -> float:
    if not before:
        return 0.0
    return 100.0 * ((after or 0.0) - before) / before


def _pct(value: float) -> str:
    rounded = round(value)
    return f"+{rounded}%" if rounded >= 0 else f"{rounded}%"


def format_label(comment: str, dps_pct: float, ehp_pct: float, price: str) -> str:
    """"AI [66 ex] +150% DPS; +101% EHP; 8 дешёвых уников" (price already formatted)."""
    return f"AI [{price}] {_pct(dps_pct)} DPS; {_pct(ehp_pct)} EHP; {comment}"


def label_from_stats(
    comment: str, base: dict[str, Any], stats: dict[str, Any], price_divine: float | None,
    exalted_per_divine: float | None = None, lang: str = "ru",
) -> str:
    return format_label(
        comment,
        percent_change(base.get(DPS_FIELD), stats.get(DPS_FIELD)),
        percent_change(base.get(EHP_FIELD), stats.get(EHP_FIELD)),
        format_price(price_divine, exalted_per_divine, lang),
    )
