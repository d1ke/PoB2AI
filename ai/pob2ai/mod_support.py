"""Mod support report: which mod lines Path of Building parses, and why the rest are not.

The engine method `mod_support` (pob2ai/lua/mod_support.lua) walks PoB's data (craftable affixes,
runes, uniques, passive tree) and groups the lines PoB marks "(Not supported in PoB yet)" by template
(numbers replaced by #). This module adds percentages and a triage of each group:

    parser     the calculation already has the stat; only a ModParser.lua pattern is missing
    mechanic   PoB has no calculation for the mechanic (Glory, Remnants, Infusions, Archon, ...)
    no-effect  the line does not change PoB's numbers (gold, rarity, pickup range, on-kill recovery, ...)
    None       not triaged yet

Triage is keyword based (TRIAGE_RULES, first match wins) and meant as a guide for picking work,
not as a verdict: check the calculation code before writing a pattern.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

CATEGORY_ORDER = [
    "affix:Item", "affix:ItemNoWeight", "affix:Corruption", "affix:Desecrated", "affix:Jewel",
    "affix:Flask", "affix:Charm", "affix:Runes", "unique",
    "tree:Normal", "tree:Notable", "tree:Keystone", "tree:ascendancy",
]
TRIAGE_KINDS = ("parser", "mechanic", "no-effect")

# (kind, regex on the lower-cased template, reason). First match wins: verified parser gaps, then lines that
# never affect PoB's numbers, then named mechanics, then generic "no effect" rules (not applied to lines that
# mention damage), then generic rule-changing mods.
_NO_DAMAGE = r"^(?!.*damage)"
_RULES: list[tuple[str, str, str]] = [
    # The calculation already has the stat; only the wording is missing (candidates for the next parser batch)
    ("parser", r"of physical damage prevented recouped as",
     "PhysicalDamageMitigated*PseudoRecoup exists in CalcDefence; needs the recoup wording"),
    ("parser", r"^has \+# to (evasion rating|maximum energy shield|armour) per # player levels",
     "local defences exist; needs a per-level local defence pattern"),
    # Never a calculation input
    ("no-effect", r"gold|rarity of|quantity of|experience gain|fish|fishing|light radius|karui stone hook|feather lure",
     "loot / experience / fishing"),
    ("no-effect", r"remnants? can be collected|pickup|pick up", "pickup range"),
    ("no-effect", r"corrupting will|crafted modifier|can roll|upgrades a socketed|when socketed into|transforms all|"
                  r"modifiers? (are|is) transformed|augment sockets?|^on corruption|bears the mark",
     "item crafting / socketing behaviour"),
    ("no-effect", r"select a|choose a|unlocks:|you discovered|you infiltrated|you secretly|enables a set of passives|"
                  r"warband|reveal new passive|walk the paths", "ascendancy choice node (handled by the tree, no stats)"),
    # Named mechanics PoB does not calculate yet
    ("mechanic", r"glory|valour|honourbound", "Glory / Valour"),
    ("mechanic", r"remnant", "Remnants"),
    ("mechanic", r"infusion", "Elemental Infusions"),
    ("mechanic", r"archon", "Archon buffs"),
    ("mechanic", r"shades?\b|shadowcloak", "Shades"),
    ("mechanic", r"fissure|aftershock", "Fissures / Aftershocks"),
    ("mechanic", r"\bcombo\b", "Combo"),
    ("mechanic", r"puppet master|command skill", "Puppet Master / Command skills"),
    ("mechanic", r"sand dis[ck]|tempest|\bbells?\b", "Sand Disks / Tempests"),
    ("mechanic", r"\bseals?\b|sealed", "Seals"),
    ("mechanic", r"plant|overgr", "Plant skills"),
    ("mechanic", r"shapeshift|animal form|human form", "Shapeshifting"),
    ("mechanic", r"ambush", "Ambushing skills"),
    ("mechanic", r"fragment skill|fragment of divinity", "Fragment skills"),
    ("mechanic", r"boosted|vampirically", "Boosted skills"),
    ("mechanic", r"detonat|hazard|rearm|\btraps?\b", "Hazards / Detonators / Traps"),
    ("mechanic", r"armour break|break armour|breaks? # armour|breaks? (# increased )?armour|fully broken|sunder|crushing blow|"
                  r"\bcrush", "Armour Break"),
    ("mechanic", r"impale", "Impale extraction details"),
    ("mechanic", r"darkness|nightguard", "Nightguard"),
    ("mechanic", r"parry|parried|while blocking|blocking skill|damage blocked|blocked is", "Parry / active Block"),
    ("mechanic", r"surpassing chance to fire|additional projectile|number of projectiles|\bfork", "projectile count chances"),
    ("mechanic", r"chance to (echo|repeat)|to be echoed|cascadable|repeatable", "Echo / Repeat chances"),
    ("mechanic", r"cooldown use", "cooldown uses"),
    ("mechanic", r"empowered", "Empowered attacks"),
    ("mechanic", r"recoup effects|\bguard\b|increases and reductions to|transformed to apply|in radius",
     "recoup speed / Guard / jewel radius effects"),
    ("mechanic", r"spectral|abyssal wasting|gruelling madness|concentration|adapt|owl feather|wisp|\bstags?\b|"
                  r"killstreak|reaper's touch|\bjade\b|defiler|mountain's teaching|redblade|mirage|primal bounty|"
                  r"embrace of the wild|flame training|stolen sight|\bsurge|divinity|satiated|unholy might|"
                  r"runefather|\btame|tamed|beasts?\b|volatility|withered", "ascendancy / unique-specific mechanic"),
    ("mechanic", r"undead|demons?\b|constructs?\b|high alert", "enemy type conditions"),
    ("mechanic", r"lucky|unlucky", "luck of enemy damage / crits"),
    ("mechanic", r"^grants? (level # )?skill|^grants level|^trigger|triggers? level|^cast level|grants? sands of time|"
                  r"^decimating strike|^divine flight", "granted or triggered skill"),
    ("mechanic", r"jagged ground|corrupted blood|anaemia|aggravat|buried blade|ready stance|\bmarks?\b|splash|"
                  r"thorns|leech can overflow|rolls only the minimum|\bground\b|exposure|debilitate",
     "ailment / weapon-specific mechanic"),
    ("mechanic", r"for each different|in the (last|past) (#|eight)|recently, up to|per enemy you've|for each enemy you've|"
                  r"for each time you|per (blinded|ignited|frozen|shocked|pinned) enemy", "counters over time (no config input yet)"),
    ("mechanic", r"when used|if used|recovery to minions|during (the )?effect|effect is not removed|alternating every|"
                  r"every # seconds|until you take no damage|stay within", "flask / charm effect details and timers"),
    ("mechanic", r"movement speed|sprint", "movement speed rules"),
    # Generic: does not change DPS or EHP (only for lines that do not mention damage)
    ("no-effect", _NO_DAMAGE + r".*(stealth|detection range|knockback|travel distance|dodge roll passes|"
                  r"intimidate|maim|hinder|blind|slow magnitude|slowing potency|daze|pin duration|^#% increased pin|"
                  r"electrocution duration|curses? (on you|you inflict have infinite)|duration of curses on you)",
     "enemy control / utility not used in DPS or EHP"),
    ("no-effect", _NO_DAMAGE + r".*(^recover |recover (#|\(|.*when|.*on )|^gain # (rage|life|mana) when|when an enemy dies|on kill|"
                  r"when you kill|killing blow|on killing|when a minion dies|when you use a|when you block|"
                  r"when hit by|when you are hit|on block|when hit$|on critical hit$|on hit$)",
     "on-event gain or recovery (PoB has no event model; buffs are set in the config)"),
    ("no-effect", _NO_DAMAGE + r".*(charges? (gained|when you|on kill)|chance to gain a charge|"
                  r"to gain an additional (frenzy|power|endurance) charge|gain an additional charge|to not consume charges|"
                  r"not remove charges|to not remove|you instead gain up to|power charges$)",
     "charge generation (charges are set in the config)"),
    ("no-effect", r"duration of (ailments|chill|ignites?|shock) (on|inflicted on) you|on you expire", "self ailment duration"),
    ("no-effect", r"corpses?|offerings? have|reservation lasts|dodge roll avoids|attribute requirements|heavy stun|"
                  r"when stunned|are destroyed", "utility / requirements / stun"),
    # Generic rule-changing lines
    ("mechanic", r"shrine|presence|allies|aura gems|minions?\b|companion|totems? (die|only|reserve)|"
                  r"no charge requirement|charm|flask", "allies / minions / flasks and charms details"),
    ("mechanic", r"spread|reflected|bypass|instead|contribut|as though|count as|does not|cannot|can't|^you take|"
                  r"taken as|is doubled|equal to", "rule-changing mod"),
]
TRIAGE_RULES: list[tuple[str, re.Pattern[str], str]] = [(k, re.compile(rx), why) for k, rx, why in _RULES]


def triage(template: str) -> tuple[str | None, str | None]:
    """(kind, reason) for a line template, or (None, None) if no rule matches."""
    text = template.lower().strip()
    for kind, rx, why in TRIAGE_RULES:
        if rx.search(text):
            return kind, why
    return None, None


def _pct(part: int, whole: int) -> float:
    return round(100.0 * part / whole, 1) if whole else 0.0


def _category_key(name: str) -> tuple[int, str]:
    return (CATEGORY_ORDER.index(name) if name in CATEGORY_ORDER else len(CATEGORY_ORDER), name)


def summarize(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Per category: line counts, share not supported (partial + unsupported) and triage counts of groups."""
    triaged: dict[str, dict[str, int]] = {}
    for group in report.get("lines", []):
        kind = group.get("triage") or triage(group["template"])[0] or "untriaged"
        cat = triaged.setdefault(group["category"], {})
        cat[kind] = cat.get(kind, 0) + group["count"]
    out: dict[str, dict[str, Any]] = {}
    for name in sorted(report.get("categories", {}), key=_category_key):
        c = report["categories"][name]
        bad = c["partial"] + c["unsupported"]
        out[name] = {
            "lines": c["lines"],
            "notSupported": bad,
            "notSupportedPct": _pct(bad, c["lines"]),
            "partial": c["partial"],
            "unsupported": c["unsupported"],
            "ignored": c["ignored"],
            "triage": triaged.get(name, {}),
        }
    return out


def annotate(report: dict[str, Any]) -> dict[str, Any]:
    """Add 'triage' and 'triageReason' to every line group (in place) and return the report."""
    for group in report.get("lines", []):
        kind, why = triage(group["template"])
        group["triage"] = kind
        group["triageReason"] = why
    return report


def select_lines(
    report: dict[str, Any],
    statuses: Iterable[str] | None = None,
    kinds: Iterable[str] | None = None,
    limit: int = 0,
    owners: int | None = None,
) -> list[dict[str, Any]]:
    """Line groups filtered by status ('partial'/'unsupported') and triage kind ('untriaged' = None),
    at most `limit` per category (0 = all), most frequent first."""
    statuses = set(statuses or ())
    kinds = set(kinds or ())
    per_cat: dict[str, int] = {}
    out = []
    for group in report.get("lines", []):
        if statuses and group["status"] not in statuses:
            continue
        if kinds and (group.get("triage") or "untriaged") not in kinds:
            continue
        n = per_cat.get(group["category"], 0)
        if limit and n >= limit:
            continue
        per_cat[group["category"]] = n + 1
        if owners is not None:
            group = dict(group, owners=group.get("owners", [])[:owners])
        out.append(group)
    out.sort(key=lambda g: (_category_key(g["category"]), -g["count"], g["template"]))
    return out


def report_output(
    report: dict[str, Any],
    statuses: Iterable[str] | None = None,
    kinds: Iterable[str] | None = None,
    limit: int = 0,
    owners: int | None = 5,
    summary_only: bool = False,
) -> dict[str, Any]:
    """The CLI's JSON: summary per category, unique item totals and the selected line groups."""
    annotate(report)
    out: dict[str, Any] = {"source": report.get("source"), "summary": summarize(report)}
    if report.get("uniques"):
        u = report["uniques"]
        out["uniques"] = dict(u, withIssuesPct=_pct(u["withIssues"], u["total"]))
    if not summary_only:
        out["lines"] = select_lines(report, statuses, kinds, limit, owners)
    return out
