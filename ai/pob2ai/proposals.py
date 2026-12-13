"""Labels for proposals shown in PoB's Compare tab.

Format (one convention for every agent):  AI [price ex] +X% DPS; +Y% EHP; comment
- price: what the change costs, always in exalted (0 = nothing to buy, "?" = unknown);
- DPS / EHP: change against the open build in percent (CombinedDPS, TotalEHP), computed by the engine;
- comment: short description in English. PoB's bitmap fonts only have ASCII glyphs (codes 0-127; checked in
  runtime/SimpleGraphic/Fonts/*.tgf), so other scripts (e.g. Cyrillic) render as garbage: labels must be ASCII.

The varying parts are padded into columns so a list of labels lines up in PoB's dropdowns. The font's digits
are tabular and a space is exactly half a digit at the dropdown size (Liberation Sans 16 px: digit 8 px,
space 4 px, "+" 8 px, "-" 5 px; also exact at 12/20/24 px), so each missing digit is padded with two spaces
and "-" gets one extra space (1 px off).
"""

from __future__ import annotations

from typing import Any

FREE = {"en": "free"}
UNKNOWN = "?"
DPS_FIELD = "CombinedDPS"
EHP_FIELD = "TotalEHP"


def format_price(divine: float | None, exalted_per_divine: float | None = None, lang: str = "en") -> str:
    """1.37 -> "1.4 div"; 0.67 with 98 ex/div -> "66 ex"; 0 -> "free"; None -> "?"."""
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


PRICE_DIGITS = 4   # up to 9999 ex
PCT_DIGITS = 4     # up to +9999%


def _pad(digits: int, width: int) -> str:
    return "  " * max(width - digits, 0)


def price_column(divine: float | None, exalted_per_divine: float | None) -> str:
    """Price in exalted, right-aligned: "   91 ex"-style padding (two spaces per missing digit)."""
    if divine is None:
        return _pad(1, PRICE_DIGITS) + "? ex"  # "?" is as wide as a digit
    if not exalted_per_divine:
        return f"{divine:.1f} div"  # no exchange rate: cannot align, still readable
    ex = max(round(divine * exalted_per_divine), 1) if divine > 0 else 0
    text = str(ex)
    return _pad(len(text), PRICE_DIGITS) + text + " ex"


def pct_column(value: float) -> str:
    """Signed percent, right-aligned: "+343%", "  +77%", "  -24%" (padding before the sign)."""
    rounded = round(value)
    digits = str(abs(rounded))
    sign = "+" if rounded >= 0 else " -"   # "-" is 3 px narrower than "+": one extra space
    return _pad(len(digits), PCT_DIGITS) + sign + digits + "%"


def check_ascii(text: str) -> str:
    """PoB can only draw ASCII; refuse anything else instead of showing garbage in the window."""
    bad = sorted({ch for ch in text if ord(ch) > 127})
    if bad:
        raise ValueError(f"PoB fonts are ASCII-only, write the label in English (non-ASCII: {''.join(bad)!r})")
    return text


def format_label(comment: str, dps_pct: float, ehp_pct: float, price: str) -> str:
    """"AI [  66 ex]   +150% DPS;   +101% EHP; 8 cheap uniques" (price already formatted as a column)."""
    return check_ascii(f"AI [{price}] {pct_column(dps_pct)} DPS; {pct_column(ehp_pct)} EHP; {comment}")


def label_from_stats(
    comment: str, base: dict[str, Any], stats: dict[str, Any], price_divine: float | None,
    exalted_per_divine: float | None = None, lang: str = "en",
) -> str:
    return format_label(
        comment,
        percent_change(base.get(DPS_FIELD), stats.get(DPS_FIELD)),
        percent_change(base.get(EHP_FIELD), stats.get(EHP_FIELD)),
        price_column(price_divine, exalted_per_divine),
    )
