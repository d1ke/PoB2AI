"""Command line interface: `python -m pob2ai <command> ...` (all output is JSON)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .buildcode import BuildCodeError, decode_build_code, encode_build_code, looks_like_xml
from .engine import PobEngine, PobEngineDied, PobEngineError
from .market import Market, MarketError
from .paths import PobPathError


def _read_build_arg(value: str) -> str:
    """BUILD argument: path to .xml / code file, "-" for stdin, or the build code itself. Returns XML."""
    if value == "-":
        text = sys.stdin.read()
    elif Path(value).is_file():
        text = Path(value).read_text(encoding="utf-8")
    else:
        text = value
    return text if looks_like_xml(text) else decode_build_code(text)


def _fields(args: argparse.Namespace) -> Any:
    if getattr(args, "all", False):
        return "all"
    if getattr(args, "fields", None):
        return [f.strip() for f in args.fields.split(",") if f.strip()]
    return None


def _read_text(value: str) -> str:
    return sys.stdin.read() if value == "-" else Path(value).read_text(encoding="utf-8")


def _engine_with_build(args: argparse.Namespace) -> PobEngine:
    pob = PobEngine().start()
    if getattr(args, "build", None):
        pob.load_build(xml=_read_build_arg(args.build))
    return pob


def cmd_setup(args: argparse.Namespace) -> Any:
    from .luajit_setup import setup_luajit

    exe = setup_luajit(force=args.force)
    return {"luajit": str(exe)}


def cmd_info(args: argparse.Namespace) -> Any:
    with PobEngine() as pob:
        return pob.info


def cmd_decode(args: argparse.Namespace) -> Any:
    sys.stdout.write(_read_build_arg(args.build))
    return None


def cmd_encode(args: argparse.Namespace) -> Any:
    sys.stdout.write(encode_build_code(_read_text(args.xml)) + "\n")
    return None


def cmd_summary(args: argparse.Namespace) -> Any:
    pob = _engine_with_build(args)
    try:
        return pob.summary(raw_items=args.raw)
    finally:
        pob.close()


def cmd_stats(args: argparse.Namespace) -> Any:
    pob = _engine_with_build(args)
    try:
        return pob.stats(_fields(args))
    finally:
        pob.close()


def cmd_what_if(args: argparse.Namespace) -> Any:
    variants: list[dict] = []
    if args.variants:
        variants.extend(json.loads(_read_text(args.variants)))
    for item_file in args.item or []:
        item: dict[str, Any] = {"raw": _read_text(item_file)}
        if args.slot:
            item["slot"] = args.slot
        variants.append({"label": Path(item_file).name, "item": item})
    for node in args.add_node or []:
        variants.append({"label": f"+{node}", "add_nodes": [node]})
    for node in args.remove_node or []:
        variants.append({"label": f"-{node}", "remove_nodes": [node]})
    if not variants:
        raise SystemExit("what-if: give --variants, --item, --add-node or --remove-node")
    pob = _engine_with_build(args)
    try:
        return pob.what_if(variants, _fields(args))
    finally:
        pob.close()


def cmd_uniques(args: argparse.Namespace) -> Any:
    pob = _engine_with_build(args)
    try:
        return pob.search_uniques(args.query, args.type, args.slot, args.limit, raw=args.raw)
    finally:
        pob.close()


def cmd_nodes(args: argparse.Namespace) -> Any:
    pob = _engine_with_build(args)
    try:
        return pob.find_nodes(args.query, args.type, reachable=args.reachable, limit=args.limit)
    finally:
        pob.close()


def _changes_from_args(args: argparse.Namespace) -> list[dict]:
    changes: list[dict] = []
    if getattr(args, "changes", None):
        changes.extend(json.loads(_read_text(args.changes)))
    for item_file in args.item or []:
        item: dict[str, Any] = {"raw": _read_text(item_file)}
        if args.slot:
            item["slot"] = args.slot
        changes.append({"item": item})
    if args.add_node:
        changes.append({"add_nodes": args.add_node})
    if args.remove_node:
        changes.append({"remove_nodes": args.remove_node})
    return changes


def _expect(args: argparse.Namespace) -> dict[str, Any]:
    return {"class": args.expect_class, "level": args.expect_level}


def cmd_gui_info(args: argparse.Namespace) -> Any:
    gui = PobEngine.connect_gui()
    try:
        return {"info": gui.info, "compare": gui.compare_list() if gui.info.get("buildOpen") else None}
    finally:
        gui.close()


def cmd_gui_open(args: argparse.Namespace) -> Any:
    gui = PobEngine.connect_gui(wait=args.wait)
    try:
        return gui.open_build(xml=_read_build_arg(args.build), name=args.name,
                              discard_unsaved=args.discard_unsaved, wait=max(args.wait, 60.0))
    finally:
        gui.close()


def cmd_gui_screenshot(args: argparse.Namespace) -> Any:
    gui = PobEngine.connect_gui(wait=args.wait)
    try:
        return {"path": str(gui.screenshot())}
    finally:
        gui.close()


def cmd_compare_list(args: argparse.Namespace) -> Any:
    gui = PobEngine.connect_gui()
    try:
        return gui.compare_list()
    finally:
        gui.close()


def cmd_compare_clear(args: argparse.Namespace) -> Any:
    gui = PobEngine.connect_gui()
    try:
        return gui.compare_clear()
    finally:
        gui.close()


def cmd_compare_show(args: argparse.Namespace) -> Any:
    gui = PobEngine.connect_gui()
    try:
        return gui.compare_show(view=args.view, index=args.index, label=args.label)
    finally:
        gui.close()


def _ex_per_div(args: argparse.Namespace) -> float | None:
    """Exalted per divine for price labels (poe.ninja); None if the market is unreachable."""
    try:
        return Market(league=getattr(args, "league", None)).rates().get("exalted")
    except MarketError:
        return None


def cmd_propose(args: argparse.Namespace) -> Any:
    from .engine import propose_to_gui

    changes = _changes_from_args(args)
    if not changes:
        raise SystemExit("propose: give --changes, --item, --add-node or --remove-node")
    gui = PobEngine.connect_gui(wait=args.wait)
    try:
        gui.wait_for_build(_expect(args), wait=args.wait)
        if bool(args.label) == bool(args.comment):
            raise SystemExit("propose: give either --comment (standard label) or --label (as is)")
        return propose_to_gui(gui, args.label, changes, show=not args.no_show, fields=_fields(args),
                              comment=args.comment, price=args.price, lang=args.lang,
                              exalted_per_divine=_ex_per_div(args) if args.comment else None)
    finally:
        gui.close()


def cmd_propose_batch(args: argparse.Namespace) -> Any:
    """Several proposals with one GUI connection and one headless engine."""
    from .engine import propose_to_gui

    proposals = json.loads(_read_text(args.file))
    gui = PobEngine.connect_gui(wait=args.wait)
    try:
        gui.wait_for_build(_expect(args), wait=args.wait)
        if args.replace:
            gui.compare_clear()
        with PobEngine() as headless:
            results = []
            ex_per_div = _ex_per_div(args) if any("comment" in p for p in proposals) else None
            for i, proposal in enumerate(proposals):
                show = args.show_last and i == len(proposals) - 1
                try:
                    results.append(propose_to_gui(
                        gui, proposal.get("label"), proposal["changes"], headless=headless, show=show,
                        fields=_fields(args), comment=proposal.get("comment"), price=proposal.get("price"),
                        exalted_per_divine=ex_per_div, lang=args.lang,
                    ))
                except (PobEngineError, ValueError) as exc:
                    results.append({"label": proposal.get("label") or proposal.get("comment"), "error": str(exc)})
            return results
    finally:
        gui.close()


def cmd_price(args: argparse.Namespace) -> Any:
    market = Market(league=args.league)
    result: dict[str, Any] = {"league": market.league, "rates": market.rates(), "prices": {}}
    for name in args.names:
        price = market.unique_price(name) if not args.currency else None
        if price is None:
            price = market.currency_price(name)
        result["prices"][name] = price.to_dict() if price else None
    return result


def cmd_market_refresh(args: argparse.Namespace) -> Any:
    market = Market(league=args.league, ttl=0)
    market.rates()
    market.unique_price("")
    market.currency_price("")
    return {"league": market.league, "cache": str(market.cache_dir), "rates": market.rates()}


def cmd_advise_uniques(args: argparse.Namespace) -> Any:
    from .advisor import best_value, rank_uniques

    market = None if args.no_prices else Market(league=args.league)
    slots = [s.strip() for s in args.slots.split(",")] if args.slots else None
    pob = _engine_with_build(args)
    try:
        base = pob.stats([args.metric])
        rows = rank_uniques(pob, slots=slots, metric=args.metric, market=market, budget=args.budget)
    finally:
        pob.close()
    for row in rows:
        row.pop("raw", None)
        row.pop("stats", None)
    out: dict[str, Any] = {"metric": args.metric, "base": base, "best": rows[: args.top]}
    if market is not None:
        out["league"] = market.league
        out["bestValue"] = best_value(rows, args.top)
    return out


def _max_tier(value: str) -> int | str | None:
    if value == "any":
        return None
    return value if value == "level" else int(value)


def cmd_advise_supports(args: argparse.Namespace) -> Any:
    from .advisor import rank_supports

    market = None if args.no_prices else Market(league=args.league)
    pob = _engine_with_build(args)
    try:
        result = rank_supports(pob, group=args.group, metric=args.metric, market=market,
                               include_lineage=not args.no_lineage, max_uncut_tier=args.max_tier)
    finally:
        pob.close()
    result["rows"] = result["rows"][: args.top]
    return result


def cmd_advise_affixes(args: argparse.Namespace) -> Any:
    from .advisor import rank_affixes

    pob = _engine_with_build(args)
    try:
        result = rank_affixes(pob, args.slot, metric=args.metric, base=args.base, item_level=args.ilvl,
                              tiers="all" if args.all_tiers else "best")
    finally:
        pob.close()
    for row in result["rows"]:
        row.pop("stats", None)
    result["rows"] = result["rows"][: args.top]
    return result


def cmd_poe2db_refresh(args: argparse.Namespace) -> Any:
    from .poe2db import ATTRIBUTION, Poe2DB

    db = Poe2DB()
    names = args.pages or []
    if not names:
        raise SystemExit("poe2db-refresh: name pages, e.g. Rings Talismans Body_Armours_str")
    return {"pages": db.refresh(names), "attribution": ATTRIBUTION}


def cmd_craft_odds(args: argparse.Namespace) -> Any:
    from .crafting import exalt_odds

    market = None if args.no_prices else Market(league=args.league)
    pob = _engine_with_build(args)
    try:
        result = exalt_odds(pob, args.slot, orb=args.orb, only_type=args.only, base=args.base, item_level=args.ilvl,
                            targets=args.target, market=market, metric=args.metric)
    finally:
        pob.close()
    result.pop("mods", None)
    result["groups"] = result["groups"][: args.top]
    return result


def cmd_mod_support(args: argparse.Namespace) -> Any:
    from .mod_support import report_output

    categories = [c.strip() for value in args.category or [] for c in value.split(",") if c.strip()]
    with PobEngine() as pob:
        report = pob.mod_support(categories or None, fresh=args.fresh, max_owners=max(args.owners, 1))
    return report_output(report, statuses=args.status, kinds=args.triage, limit=args.limit,
                         owners=args.owners, summary_only=args.summary)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pob2ai", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    def with_build(p: argparse.ArgumentParser, required: bool = True) -> None:
        help_text = "build: path to .xml or code file, '-' for stdin, or a build code"
        if required:
            p.add_argument("build", help=help_text)
        else:
            p.add_argument("--build", help=help_text)

    def with_fields(p: argparse.ArgumentParser) -> None:
        p.add_argument("--fields", help="comma-separated output fields (default: PoB comparison stats)")
        p.add_argument("--all", action="store_true", help="return every scalar output field")

    p = sub.add_parser("setup", help="prepare repo-local LuaJIT for PoB (Windows)")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_setup)

    p = sub.add_parser("info", help="engine and data versions")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("decode", help="build code -> XML")
    p.add_argument("build")
    p.set_defaults(func=cmd_decode)

    p = sub.add_parser("encode", help="build XML file -> build code")
    p.add_argument("xml", help="path to XML file or '-'")
    p.set_defaults(func=cmd_encode)

    p = sub.add_parser("summary", help="class, skills, items, tree of a build")
    with_build(p)
    p.add_argument("--raw", action="store_true", help="include raw item text")
    p.set_defaults(func=cmd_summary)

    p = sub.add_parser("stats", help="calculated stats of a build")
    with_build(p)
    with_fields(p)
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("what-if", help="stat deltas of hypothetical changes")
    with_build(p)
    with_fields(p)
    p.add_argument("--variants", help="JSON file with a list of variants (see PobEngine.what_if)")
    p.add_argument("--item", action="append", help="file with item text to equip (repeatable)")
    p.add_argument("--slot", help="slot for --item (default: item's primary slot)")
    p.add_argument("--add-node", action="append", help="passive node id or name, with path (repeatable)")
    p.add_argument("--remove-node", action="append", help="allocated node id or name (repeatable)")
    p.set_defaults(func=cmd_what_if)

    p = sub.add_parser("uniques", help="search unique items")
    with_build(p, required=False)
    p.add_argument("--query", help="substring of name, base or mod text")
    p.add_argument("--type", help="item type, e.g. Ring, Helmet, 'Body Armour'")
    p.add_argument("--slot", help="only items valid for this slot")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--raw", action="store_true", help="include raw item text")
    p.set_defaults(func=cmd_uniques)

    p = sub.add_parser("nodes", help="search passive tree nodes")
    with_build(p, required=False)
    p.add_argument("--query", help="substring of node name or stat text")
    p.add_argument("--type", help="Normal, Notable, Keystone, ...")
    p.add_argument("--reachable", action="store_true", help="only allocated or reachable nodes")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_nodes)

    # Running PoB window (via the PoB2AI bridge)
    p = sub.add_parser("gui-info", help="check the connection to a running PoB window")
    p.set_defaults(func=cmd_gui_info)

    p = sub.add_parser("gui-open", help="open a build in the PoB window (replaces the open build)")
    with_build(p)
    p.add_argument("--name", help="build name shown in PoB")
    p.add_argument("--discard-unsaved", action="store_true", help="replace the open build even with unsaved changes")
    p.add_argument("--wait", type=float, default=0.0, help="seconds to wait for the PoB window to respond")
    p.set_defaults(func=cmd_gui_open)

    p = sub.add_parser("gui-screenshot", help="save a screenshot of the PoB window and print its path")
    p.add_argument("--wait", type=float, default=0.0)
    p.set_defaults(func=cmd_gui_screenshot)

    p = sub.add_parser("compare-list", help="comparison builds in the PoB window's Compare tab")
    p.set_defaults(func=cmd_compare_list)

    p = sub.add_parser("compare-clear", help="remove all agent ('AI: ...') comparison builds")
    p.set_defaults(func=cmd_compare_clear)

    p = sub.add_parser("compare-show", help="switch the PoB window to the Compare tab (view and/or entry)")
    p.add_argument("--view", choices=["summary", "tree", "skills", "items", "calcs", "config"])
    p.add_argument("--index", type=int, help="comparison entry to select (1-based)")
    p.add_argument("--label", help="comparison entry to select, by exact label")
    p.set_defaults(func=cmd_compare_show)

    p = sub.add_parser("propose", help="show a modified copy of the open build in PoB's Compare tab")
    p.add_argument("--comment", help="short description in English (PoB fonts are ASCII-only); the label becomes "
                                     "'AI [price] +X%% DPS; +Y%% EHP; <comment>' with DPS/EHP computed")
    p.add_argument("--price", type=float, help="cost of the change in divine (0 = nothing to buy; omit if unknown)")
    p.add_argument("--label", help="use this label as is instead of the standard one")
    p.add_argument("--changes", help="JSON file with a list of changes (what_if variant format)")
    p.add_argument("--item", action="append", help="file with item text to equip (repeatable)")
    p.add_argument("--slot", help="slot for --item (default: item's primary slot)")
    p.add_argument("--add-node", action="append", help="passive node id or name to allocate (repeatable)")
    p.add_argument("--remove-node", action="append", help="passive node id or name to remove (repeatable)")
    p.add_argument("--no-show", action="store_true", help="don't switch the window to the Compare view")
    p.add_argument("--wait", type=float, default=0.0, help="seconds to wait for an idle PoB window to respond")
    p.add_argument("--expect-class", help="only propose if the open build has this class (e.g. Druid)")
    p.add_argument("--expect-level", type=int, help="only propose if the open build has this level")
    p.add_argument("--lang", default="en", help="language of fixed words in labels")
    p.add_argument("--league")
    with_fields(p)
    p.set_defaults(func=cmd_propose)

    p = sub.add_parser("propose-batch", help="several proposals from a JSON list of {label, changes}")
    p.add_argument("file", help="JSON list of {comment, price?, changes} (standard label) or {label, changes}")
    p.add_argument("--lang", default="en", help="language of fixed words in labels")
    p.add_argument("--league")
    p.add_argument("--wait", type=float, default=0.0, help="seconds to wait for an idle PoB window to respond")
    p.add_argument("--show-last", action="store_true", help="switch the window to Compare on the last proposal")
    p.add_argument("--replace", action="store_true", help="remove earlier 'AI: ...' comparisons first")
    p.add_argument("--expect-class", help="only propose if the open build has this class (e.g. Druid)")
    p.add_argument("--expect-level", type=int, help="only propose if the open build has this level")
    with_fields(p)
    p.set_defaults(func=cmd_propose_batch)

    # PoB coverage
    p = sub.add_parser("mod-support", help="which mod lines PoB cannot parse yet, per data category, with triage")
    p.add_argument("--category", action="append",
                   help="affix:Item, affix:ItemNoWeight, affix:Corruption, affix:Desecrated, affix:Jewel, affix:Flask, "
                        "affix:Charm, affix:Runes, unique, tree:Normal, tree:Notable, tree:Keystone, tree:ascendancy, "
                        "or a prefix (affix, tree); repeatable or comma-separated (default: all)")
    p.add_argument("--status", action="append", choices=["unsupported", "partial"], help="only these line statuses")
    p.add_argument("--triage", action="append", choices=["parser", "mechanic", "no-effect", "data", "untriaged"],
                   help="only line groups with this triage")
    p.add_argument("--fresh", action="store_true",
                   help="re-parse with the current ModParser.lua instead of Data/ModCache.lua (use while editing the parser)")
    p.add_argument("--summary", action="store_true", help="counts only, no line list")
    p.add_argument("--limit", type=int, default=0, help="max line groups per category (0 = all)")
    p.add_argument("--owners", type=int, default=5, help="owners (mod ids, unique or node names) shown per line group")
    p.set_defaults(func=cmd_mod_support)

    # Market prices (poe.ninja)
    p = sub.add_parser("price", help="poe.ninja price of uniques or currency (in divine and exalted)")
    p.add_argument("names", nargs="+", help="e.g. 'Astramentis' 'Headhunter, Heavy Belt' 'Exalted Orb'")
    p.add_argument("--currency", action="store_true", help="look the names up as currency/exchange items only")
    p.add_argument("--league", help="league (default: poe.ninja's current softcore league)")
    p.set_defaults(func=cmd_price)

    p = sub.add_parser("market-refresh", help="download fresh poe.ninja prices into the cache")
    p.add_argument("--league")
    p.set_defaults(func=cmd_market_refresh)

    p = sub.add_parser("advise-uniques", help="rank unique swaps for a build, with prices")
    with_build(p)
    p.add_argument("--metric", default="CombinedDPS", help="output field to maximise (e.g. CombinedDPS, TotalEHP)")
    p.add_argument("--slots", help="comma-separated slots (default: all gear slots)")
    p.add_argument("--budget", type=float, help="max price per item in divine")
    p.add_argument("--top", type=int, default=10)
    p.add_argument("--no-prices", action="store_true", help="skip poe.ninja")
    p.add_argument("--league")
    p.set_defaults(func=cmd_advise_uniques)

    p = sub.add_parser("advise-supports", help="rank support gems for a skill group")
    with_build(p)
    p.add_argument("--group", type=int, help="socket group index (default: main skill)")
    p.add_argument("--metric", default="CombinedDPS")
    p.add_argument("--top", type=int, default=15)
    p.add_argument("--no-lineage", action="store_true", help="skip lineage supports")
    p.add_argument("--max-tier", type=_max_tier, default="level",
                   help="only supports cuttable up to this uncut gem tier: a number, 'level' (default: what drops "
                        "at the build's character level - the first character in a league) or 'any'; later characters "
                        "in a league can use any tier: --max-tier 5")
    p.add_argument("--no-prices", action="store_true", help="skip poe.ninja (prices of lineage gems)")
    p.add_argument("--league")
    p.set_defaults(func=cmd_advise_supports)

    p = sub.add_parser("advise-affixes", help="value of each affix that can roll on a slot's base")
    with_build(p)
    p.add_argument("--slot", required=True, help="e.g. 'Ring 1', 'Body Armour', 'Weapon 1'")
    p.add_argument("--base", help="evaluate a fresh rare of this base instead of the equipped item")
    p.add_argument("--ilvl", type=int, help="item level cap for affix tiers (default: the item's level, else 82)")
    p.add_argument("--all-tiers", action="store_true", help="every tier, not only the best per group")
    p.add_argument("--metric", default="CombinedDPS")
    p.add_argument("--top", type=int, default=15)
    p.set_defaults(func=cmd_advise_affixes)

    # Crafting (mod weights: poe2db.tw, CC BY-NC-SA 3.0, cached locally)
    p = sub.add_parser("poe2db-refresh", help="download poe2db mod pages into the local cache")
    p.add_argument("pages", nargs="*", help="page names, e.g. Rings Talismans Body_Armours_str_int")
    p.set_defaults(func=cmd_poe2db_refresh)

    p = sub.add_parser("craft-odds", help="what the next Exalted Orb adds to an item, with odds and value")
    with_build(p)
    p.add_argument("--slot", required=True)
    p.add_argument("--orb", default="Exalted Orb", choices=["Exalted Orb", "Greater Exalted Orb", "Perfect Exalted Orb"])
    p.add_argument("--only", choices=["Prefix", "Suffix"], help="as with Omen of Sinistral/Dextral Exaltation")
    p.add_argument("--base", help="a fresh rare of this base instead of the equipped item")
    p.add_argument("--ilvl", type=int, help="item level (default: the item's)")
    p.add_argument("--target", action="append", help="mod group or id you want (repeatable)")
    p.add_argument("--metric", default="CombinedDPS", help="value each outcome by this stat ('' to skip)")
    p.add_argument("--top", type=int, default=15)
    p.add_argument("--no-prices", action="store_true")
    p.add_argument("--league")
    p.set_defaults(func=cmd_craft_odds)

    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        result = args.func(args)
    except (PobEngineError, PobEngineDied, PobPathError, BuildCodeError, MarketError) as exc:
        json.dump({"error": str(exc)}, sys.stderr, ensure_ascii=False)
        sys.stderr.write("\n")
        return 1
    if result is not None:
        json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    return 0
