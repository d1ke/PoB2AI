"""MCP server for PoB2AI: Path of Building (PoE2) calculations, advice, prices and the PoB window as MCP tools.

    pip install -e "ai[mcp]"          # the official MCP Python SDK (mcp >= 2.3); the rest of pob2ai needs nothing
    python -m pob2ai.mcp_server       # stdio (what Claude Code / Claude Desktop / Cursor launch)
    python -m pob2ai.mcp_server --transport streamable-http --port 8765     # http://127.0.0.1:8765/mcp

A thin wrapper: the tools are methods of pob2ai.toolbox.Toolbox (one long-lived headless PoB engine holding
the working build, plus an on-demand connection to the PoB window); this module only declares their input
schemas and descriptions and turns results into compact JSON text.
"""

import argparse
import functools
import ipaddress
import json
import sys
from typing import Annotated, Any, Callable, Literal

from pydantic import Field
from typing_extensions import Required, TypedDict

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import TextContent, ToolAnnotations

from .buildcode import BuildCodeError
from .engine import PobEngineDied, PobEngineError
from .market import MarketError
from .paths import PobPathError
from .poe2db import Poe2DBError
from .toolbox import Toolbox, ToolboxError, clean_error

INSTRUCTIONS = """\
Path of Building (PoE2) as tools: exact build numbers from PoB's own calculator, upgrade searches, poe.ninja \
prices, Exalted Orb odds, and the user's Path of Building window.

Workflow: load_build (build code, XML, file, or from_window=true to copy the build open in the user's PoB window) \
-> summary / stats -> what_if (hypothetical items, nodes; the build is unchanged) and rank_* searches -> \
apply_changes to edit the working build -> gui_propose / gui_propose_batch to show results in the PoB window's \
Compare tab. The server keeps one working build in memory, so calls after load_build take milliseconds.

Rules:
- The build open in the PoB window belongs to the user: it is never edited. Suggestions go to its Compare tab \
as "AI [price ex] +X% DPS; +Y% EHP; comment" (DPS/EHP computed for you, padded into columns so the labels \
line up). Pass expect_class/expect_level so a \
proposal never lands on the wrong build. gui_open_build replaces the open build: only when the task needs it, \
and discard_unsaved=true only after the user explicitly agreed to lose unsaved changes.
- Proposal comments: short, English, ASCII only (PoB's fonts have no other glyphs). Talk to the user in their \
own language. price is given in divine (the label shows exalted): 0 = nothing to buy, omit if unknown.
- DPS = CombinedDPS, EHP = TotalEHP. A zero delta does not prove a node or item useless (utility, conditions \
not set in the config): read its text before advising to drop it.
- Supports: uncutTier N = cut from an Uncut Support Gem of level N or higher. Those gems drop from area level \
16/33/45/55 for N = 2/3/4/5, so a league's FIRST character only gets the tiers of its level: rank_supports and \
best_support_set limit to that by default; ask whether this is the first character and pass max_uncut_tier=5 for \
later ones. Supports outside the game's cutting window (uncutTier missing, not lineage) must not be suggested as \
regular gems. Supports with side effects the metric misses (Ambrosia spends mana flask charges; swapping out Life \
Leech loses the leech): offer a variant without them too.
- Imported builds often lack resistancePenalty, so PoB applies the endgame -60%, and have no quest rewards \
ticked (Spirit, life, resistances too low): set_config both for campaign characters (quest inputs by the \
character's level, see get_config).
- Prices: poe.ninja, current softcore league, cached 30 min; rare items are never priced. Exalted odds use \
community weight estimates from poe2db.tw (CC BY-NC-SA 3.0): quote the attribution with them.
"""

# -- input schemas ------------------------------------------------------------------------


class ItemRef(TypedDict, total=False):
    raw: Annotated[str, Field(description="item text in PoB/game copy format (Rarity: ..., name, base, mod lines)")]
    unique: Annotated[str, Field(description="a unique by name instead of raw text, e.g. 'Andvarius' or 'Andvarius, Gold Ring'")]
    slot: Annotated[str, Field(description="'Weapon 1', 'Weapon 2', 'Helmet', 'Body Armour', 'Gloves', 'Boots', "
                                           "'Amulet', 'Ring 1', 'Ring 2', 'Belt', ...; default: the item's first free slot")]


NodeRefs = list[int | str]


class Variant(TypedDict, total=False):
    label: Annotated[str, Field(description="name of the variant in the result")]
    item: Annotated[ItemRef, Field(description="equip this item")]
    add_nodes: Annotated[NodeRefs, Field(description="passive node ids or names to allocate, with the travel path")]
    remove_nodes: Annotated[NodeRefs, Field(description="allocated node ids or names to remove (dependants go too)")]


class GemChange(TypedDict, total=False):
    name: Required[Annotated[str, Field(description="gem name, e.g. 'Martial Tempo II'")]]
    replaces: Annotated[str, Field(description="gem in the group to swap out")]
    group: Annotated[int, Field(description="socket group index (default: the main skill's group)")]
    index: Annotated[int, Field(description="slot in the group to set instead of `replaces`")]
    level: int
    quality: int


class ModChange(TypedDict, total=False):
    slot: Required[str]
    lines: Required[Annotated[list[str], Field(description="mod lines; ranges like '(28-40)' are rolled at `roll`")]]
    roll: Annotated[float, Field(description="0 = min roll, 1 = max (default 0.5)")]


class Change(TypedDict, total=False):
    level: Annotated[int, Field(description="set the character level")]
    item: Annotated[ItemRef, Field(description="equip this item")]
    add_nodes: Annotated[NodeRefs, Field(description="allocate these passive nodes (ids or names) with their paths")]
    remove_nodes: Annotated[NodeRefs, Field(description="deallocate these nodes")]
    skill: Annotated[str, Field(description="add a socket group in PoB paste format, e.g. 'Fireball 20/0  1\\nSpell Echo 20/0  1'")]
    gem: Annotated[GemChange, Field(description="put a gem into a socket group")]
    add_mod: Annotated[ModChange, Field(description="add mod lines (e.g. a crafted affix) to the item in a slot")]
    main_skill: Annotated[int, Field(description="socket group index to make the main skill")]


class Proposal(TypedDict, total=False):
    comment: Annotated[str, Field(description="short English ASCII description; the label becomes "
                                              "'AI [price ex] +X% DPS; +Y% EHP; comment'")]
    price: Annotated[float | None, Field(description="cost in divine: 0 = nothing to buy, omit/null = unknown")]
    changes: Annotated[list[Change], Field(description="changes to the build (applied to a copy)")]
    label: Annotated[str, Field(description="a ready label instead of comment (only if the standard one does not fit)")]


Fields = Annotated[list[str] | None, Field(description="PoB output fields, e.g. ['CombinedDPS', 'Life', 'TotalEHP', "
                                                       "'FireResist']; default: a short DPS/defence set")]
Metric = Annotated[str, Field(description="output field to maximise: CombinedDPS (default), TotalEHP, Life, ...")]
League = Annotated[str | None, Field(description="poe.ninja league (default: the current softcore league)")]
Wait = Annotated[float, Field(description="seconds to keep retrying while the PoB window does not answer (max 120)")]
Top = Annotated[int, Field(description="number of rows to return", ge=1, le=200)]
ExpectClass = Annotated[str | None, Field(description="refuse unless the window's open build has this class, e.g. 'Druid'")]
ExpectLevel = Annotated[int | None, Field(description="refuse unless the window's open build has this level")]
Source = Annotated[Literal["window", "headless"], Field(
    description="'window': apply changes to a copy of the build open in the window (default); "
                "'headless': start from the working build of this server (e.g. one planned with apply_changes)")]

# -- tool registration ----------------------------------------------------------------------

_EXPECTED_ERRORS = (ToolboxError, PobEngineError, PobEngineDied, PobPathError, BuildCodeError, MarketError,
                    Poe2DBError, ValueError, KeyError, FileNotFoundError)


def to_json(result: Any) -> str:
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"), default=str)


def _wrap(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Expected failures become tool errors with a readable message; results become compact JSON."""

    @functools.wraps(fn)
    def run(**kwargs: Any) -> Any:
        try:
            result = fn(**kwargs)
        except ToolError:
            raise
        except _EXPECTED_ERRORS as exc:
            raise ToolError(clean_error(str(exc) if not isinstance(exc, KeyError) else f"missing field {exc}")) from None
        if isinstance(result, (str, list)) and (isinstance(result, str) or any(isinstance(r, (Image, TextContent)) for r in result)):
            return result
        return to_json(result)

    return run


READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
READ_NET = ToolAnnotations(read_only_hint=True, open_world_hint=True)
EDIT = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
WINDOW = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
WINDOW_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)


def build_server(toolbox: Toolbox | None = None) -> MCPServer:
    """An MCPServer whose tools call `toolbox` (a new Toolbox by default)."""
    box = toolbox or Toolbox()
    server = MCPServer("pob2ai", title="Path of Building (PoE2) for agents", instructions=INSTRUCTIONS, version="0.1.0")

    def tool(title: str, annotations: ToolAnnotations) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def register(fn: Callable[..., Any]) -> Callable[..., Any]:
            server.add_tool(_wrap(fn), name=fn.__name__, title=title, description=(fn.__doc__ or "").strip(),
                            annotations=annotations, structured_output=False)
            return fn
        return register

    # -- build -------------------------------------------------------------------------------

    @tool("Load a build", EDIT)
    def load_build(
        build: Annotated[str | None, Field(description="a PoB build code or build XML text")] = None,
        path: Annotated[str | None, Field(description="path to a .xml or build-code file on this computer")] = None,
        from_window: Annotated[bool, Field(description="copy the build open in the user's PoB window")] = False,
        name: str | None = None,
    ) -> dict:
        """Make a build the server's working build (replaces the previous one). Give exactly one of build, path,
        from_window. Returns its summary and key stats. Other build tools work on this build."""
        return box.load_build(build=build, path=path, from_window=from_window, name=name)

    @tool("New empty build", EDIT)
    def new_build(
        class_name: Annotated[str | None, Field(description="e.g. 'Witch', 'Warrior', 'Druid'")] = None,
        ascendancy: Annotated[str | None, Field(description="e.g. 'Infernalist'")] = None,
        level: Annotated[int | None, Field(ge=1, le=100)] = None,
    ) -> dict:
        """Start an empty working build (for planning from scratch); add skills, items and nodes with apply_changes."""
        return box.new_build(class_name, ascendancy, level)

    @tool("Build summary", READ)
    def summary(raw_items: Annotated[bool, Field(description="include each item's raw text")] = False) -> dict:
        """Class, level, socket groups with gems, equipped items with mod lines (lines PoB cannot calculate are
        marked), allocated keystones/notables of the working build."""
        return box.summary(raw_items)

    @tool("Calculated stats", READ)
    def stats(fields: Fields = None,
              all: Annotated[bool, Field(description="every scalar PoB output (hundreds of fields)")] = False) -> dict:
        """PoB's calculated stats of the working build (CombinedDPS, Life, TotalEHP, resistances, ...)."""
        return box.stats(fields, all_fields=all)

    @tool("Skill damage by part", READ)
    def skill_breakdown(
        group: Annotated[int | None, Field(description="socket group index (summary socketGroups); default: the main one")] = None,
    ) -> dict:
        """Damage of every skill and stat set of a socket group (e.g. Normal Strikes / Fast Strikes / Final Strike and
        a triggered skill), like the in-game skill window: DPS, average hit, hit chance, crit, speed and per hand
        damage ranges by type. Compare it with the player's in-game numbers to check the build matches the game; the
        enemy config (enemyIsBoss, enemyLevel) changes DPS but not the ranges. The build is unchanged."""
        return box.skill_breakdown(group)

    @tool("Read config", READ)
    def get_config(names: Annotated[list[str] | None, Field(description="config input names; default: all set inputs")] = None) -> dict:
        """PoB Config tab inputs of the working build: {values: set inputs, defaults: defaults of unset ones}."""
        return box.get_config(names)

    @tool("Change config", EDIT)
    def set_config(values: Annotated[dict[str, str | int | float | bool], Field(
        description="config inputs, e.g. {'resistancePenalty': -20, 'enemyLevel': 70, 'conditionOnFullLife': true}")]) -> dict:
        """Set PoB Config tab inputs (enemy, conditions, resistance penalty) of the working build; returns key stats
        and their change."""
        return box.set_config(values)

    @tool("What if", READ)
    def what_if(
        variants: Annotated[list[Variant], Field(description="each: an item to equip, nodes to add, or nodes to remove")],
        fields: Fields = None,
        include_stats: Annotated[bool, Field(description="also return full stats per variant, not only the delta")] = False,
    ) -> dict:
        """Stat changes of hypothetical changes, each evaluated alone against the working build (which is not
        modified). Items may be given as raw text or by unique name. A failing variant reports its own error."""
        return box.what_if(variants, fields, include_stats)

    @tool("Apply changes", EDIT)
    def apply_changes(
        changes: Annotated[list[Change], Field(description="applied in order; all or nothing")],
        fields: Fields = None,
    ) -> dict:
        """Edit the working build: level, items (raw or unique name), passive nodes, skills, gems, extra mod lines,
        main skill. The build is restored if any change fails. Returns new stats and the delta."""
        return box.apply_changes(changes, fields)

    @tool("Export build", READ)
    def export_build(format: Annotated[Literal["code", "xml"], Field(description="'code' (PoB build code) or 'xml'")] = "code") -> dict:
        """The working build as a PoB build code (to paste into Path of Building) or XML."""
        return box.export_build(format)

    @tool("Search uniques", READ)
    def search_uniques(
        query: Annotated[str | None, Field(description="substring of name, base or mod text")] = None,
        item_type: Annotated[str | None, Field(description="e.g. 'Ring', 'Helmet', 'Body Armour', 'Bow'")] = None,
        slot: Annotated[str | None, Field(description="only uniques that fit this slot")] = None,
        max_level: Annotated[int | None, Field(description="only uniques with a level requirement up to this")] = None,
        limit: Annotated[int, Field(ge=1, le=500)] = 20,
        raw: Annotated[bool, Field(description="include raw item text")] = False,
    ) -> list:
        """Unique items PoB knows (all uniques in the game data), with mod lines and requirements."""
        return box.search_uniques(query, item_type, slot, max_level, limit, raw)

    @tool("Search passive nodes", READ)
    def find_nodes(
        query: Annotated[str | None, Field(description="substring of node name or stat text")] = None,
        node_type: Annotated[str | None, Field(description="'Normal', 'Notable', 'Keystone', ...")] = None,
        reachable: Annotated[bool, Field(description="only nodes allocated or reachable from the working build's tree")] = False,
        allocated: Annotated[bool | None, Field(description="only allocated (true) / unallocated (false) nodes")] = None,
        limit: Annotated[int, Field(ge=1, le=1000)] = 30,
    ) -> list:
        """Passive tree nodes with ids, stats and path length from the working build's tree."""
        return box.find_nodes(query, node_type, reachable, allocated, limit)

    # -- advice --------------------------------------------------------------------------------

    @tool("Best unique upgrades", READ_NET)
    def rank_uniques(
        slots: Annotated[list[str] | None, Field(description="gear slots to try (default: weapons, armour, jewellery)")] = None,
        metric: Metric = "CombinedDPS",
        budget: Annotated[float | None, Field(description="max price per item in divine (unpriced items stay)")] = None,
        top: Top = 10,
        prices: Annotated[bool, Field(description="add poe.ninja prices and gain per divine")] = True,
        league: League = None,
        min_gain: Annotated[float, Field(description="drop rows whose metric gain is not above this")] = 0.0,
    ) -> dict:
        """Tries every unique the character can use in each slot; best gains by metric, and best value
        (gain per divine) with prices. Takes a few seconds."""
        return box.rank_uniques(slots, metric, budget, top, prices, league, min_gain)

    @tool("Best passive nodes", READ)
    def rank_nodes(
        node_type: Annotated[str | None, Field(description="'Notable' (default), 'Normal', 'Keystone'; null = all")] = "Notable",
        metric: Metric = "CombinedDPS",
        max_points: Annotated[int | None, Field(description="only nodes reachable within this many points")] = None,
        top: Top = 15,
    ) -> dict:
        """Every reachable unallocated node with its travel path, ranked by metric gain per passive point."""
        return box.rank_nodes(node_type, metric, max_points, top)

    @tool("Best support gems", READ_NET)
    def rank_supports(
        group: Annotated[int | None, Field(description="socket group index (default: the main skill)")] = None,
        metric: Metric = "CombinedDPS",
        max_uncut_tier: Annotated[int | Literal["level", "any"] | None, Field(
            description="highest support tier (Uncut Support Gem level) to use. 'level' (default; also null): what "
                        "drops at the build's character level (tier 2 from area level 16, 3 from 33, 4 from 45, 5 from "
                        "55) - for the FIRST character in a league. Later characters in a league can use any tier: 5. "
                        "1-5: that tier. 'any': every support PoB knows")] = "level",
        include_lineage: bool = True,
        top: Top = 15,
        prices: bool = True,
        league: League = None,
    ) -> dict:
        """Support gems for a skill group, one row per gem: the best swap for a current support and the gain of
        adding it to a free socket (PoE2: one support per family). By default only tiers the character can get at its
        level (first character in a league); pass max_uncut_tier=5 for later characters. The result says maxUncutTier."""
        return box.rank_supports(group, metric, max_uncut_tier, include_lineage, top, prices, league)

    @tool("Best support set", READ_NET)
    def best_support_set(
        group: Annotated[int | None, Field(description="socket group index (default: the main skill)")] = None,
        metric: Metric = "CombinedDPS",
        max_uncut_tier: Annotated[int | Literal["level", "any"] | None, Field(
            description="highest support tier (Uncut Support Gem level) to use. 'level' (default; also null): what "
                        "drops at the build's character level (tier 2 from area level 16, 3 from 33, 4 from 45, 5 from "
                        "55) - for the FIRST character in a league. Later characters in a league can use any tier: 5. "
                        "1-5: that tier. 'any': every support PoB knows")] = "level",
        max_swaps: Annotated[int | None, Field(description="stop after this many swaps")] = None,
        prices: bool = True,
        league: League = None,
    ) -> dict:
        """Greedy plan for all supports of a group: swap in the best support, recalculate, repeat. The working
        build is left as it was; the result has `changes` ready for gui_propose or apply_changes. Tier limit as in
        rank_supports: by default what drops at the build's level (first character in a league), 5 for later ones."""
        return box.best_support_set(group, metric, max_uncut_tier, max_swaps, prices, league)

    @tool("Best affixes for a slot", READ)
    def rank_affixes(
        slot: Annotated[str, Field(description="e.g. 'Ring 1', 'Body Armour', 'Weapon 1'")],
        base: Annotated[str | None, Field(description="evaluate a fresh rare of this base instead of the equipped item")] = None,
        item_level: Annotated[int | None, Field(description="item level cap for tiers (default: the item's, else 82)")] = None,
        metric: Metric = "CombinedDPS",
        all_tiers: Annotated[bool, Field(description="every tier, not only the best per mod group")] = False,
        top: Top = 15,
    ) -> dict:
        """What each affix that can roll on the slot's base would add to the build (best tier per group)."""
        return box.rank_affixes(slot, base, item_level, metric, all_tiers, top)

    # -- market and crafting ---------------------------------------------------------------------

    @tool("Market prices", READ_NET)
    def price(
        names: Annotated[list[str], Field(description="uniques ('Astramentis' or 'Title, Base') or exchange items "
                                                      "('Exalted Orb', essences, runes, omens, uncut gems...)")],
        currency_only: Annotated[bool, Field(description="look the names up as exchange items only")] = False,
        league: League = None,
    ) -> dict:
        """poe.ninja prices in divine and exalted (cheapest non-corrupted listing for uniques). Rare items are
        never priced; None = not tracked."""
        return box.price(names, currency_only, league)

    @tool("Currency rates", READ_NET)
    def rates(league: League = None) -> dict:
        """Exchange rates per Divine Orb (exalted, chaos) in the current league."""
        return box.rates(league)

    @tool("Exalted Orb odds", READ_NET)
    def exalt_odds(
        slot: Annotated[str, Field(description="slot of the rare item to exalt, e.g. 'Weapon 1'")],
        orb: Literal["Exalted Orb", "Greater Exalted Orb", "Perfect Exalted Orb"] = "Exalted Orb",
        only_type: Annotated[Literal["Prefix", "Suffix"] | None, Field(
            description="as with Omen of Sinistral (Prefix) / Dextral (Suffix) Exaltation")] = None,
        base: Annotated[str | None, Field(description="a fresh rare of this base instead of the equipped item")] = None,
        item_level: int | None = None,
        targets: Annotated[list[str] | None, Field(description="mod groups or mod ids you want -> targetProbability "
                                                               "and costPerHit")] = None,
        metric: Annotated[str | None, Field(description="value each outcome by this stat (null: skip)")] = "CombinedDPS",
        prices: bool = True,
        league: League = None,
        top: Top = 15,
    ) -> dict:
        """Which mod the next Exalted Orb adds to an item: probability per mod group (community weights from
        poe2db.tw, CC BY-NC-SA 3.0), expected gain, cost per try and per hit."""
        return box.exalt_odds(slot, orb, only_type, base, item_level, targets, metric, prices, league, top)

    # -- the PoB window ----------------------------------------------------------------------------

    @tool("PoB window status", READ)
    def gui_info(wait: Wait = 0.0) -> dict:
        """Is the user's Path of Building window reachable; class/level/main skill and key stats of its open
        build; its Compare tab entries (ai=true: added by agents)."""
        return box.gui_info(wait)

    @tool("Open a build in the PoB window", WINDOW_DESTRUCTIVE)
    def gui_open_build(
        build: Annotated[str | None, Field(description="a PoB build code or XML")] = None,
        path: Annotated[str | None, Field(description="a .xml or build-code file")] = None,
        from_headless: Annotated[bool, Field(description="open this server's working build")] = False,
        name: Annotated[str | None, Field(description="build name shown in PoB")] = None,
        discard_unsaved: Annotated[bool, Field(description="replace a build with unsaved changes; ONLY after the user "
                                                           "explicitly agreed to lose them")] = False,
        wait: Wait = 0.0,
    ) -> dict:
        """Open a build in the PoB window, replacing the open one (this also clears its Compare tab). Refuses
        when the open build has unsaved changes."""
        return box.gui_open_build(build, path, from_headless, name, discard_unsaved, wait)

    @tool("Propose a change in the PoB window", WINDOW)
    def gui_propose(
        comment: Annotated[str | None, Field(description="short English ASCII description, e.g. 'Andvarius instead of "
                                                         "Ring 1'; the label becomes 'AI [price ex] +X% DPS; +Y% EHP; comment'")] = None,
        price: Annotated[float | None, Field(description="cost in divine (the label shows it in exalted): 0 = nothing to "
                                                        "buy, omit = unknown ('? ex')")] = None,
        changes: Annotated[list[Change] | None, Field(description="changes (same format as apply_changes)")] = None,
        source: Source = "window",
        expect_class: ExpectClass = None,
        expect_level: ExpectLevel = None,
        show: Annotated[bool, Field(description="switch the window to the Compare tab")] = True,
        label: Annotated[str | None, Field(description="a ready label instead of comment (rarely needed)")] = None,
        wait: Wait = 0.0,
    ) -> dict:
        """Show a changed copy of a build in the PoB window's Compare tab; the user's open build stays untouched.
        Returns the label and the delta against the open build."""
        return box.gui_propose(comment, price, changes, source, expect_class, expect_level, show, label, wait)

    @tool("Propose several changes in the PoB window", WINDOW)
    def gui_propose_batch(
        proposals: Annotated[list[Proposal], Field(description="each: {comment, price?, changes} (or a ready label)")],
        source: Source = "window",
        expect_class: ExpectClass = None,
        expect_level: ExpectLevel = None,
        replace: Annotated[bool, Field(description="first remove earlier agent ('AI ...') comparisons")] = False,
        show_last: Annotated[bool, Field(description="switch the window to Compare after the last one")] = True,
        wait: Wait = 0.0,
    ) -> dict:
        """Several Compare-tab proposals at once (one window connection); a failing proposal reports its own error.
        Use replace=true to swap the whole earlier set for a new one."""
        return box.gui_propose_batch(proposals, source, expect_class, expect_level, replace, show_last, wait)

    @tool("List Compare entries", READ)
    def gui_compare_list(wait: Wait = 0.0) -> list:
        """Compare-tab entries of the PoB window: index, label, active, ai (true = added by an agent)."""
        return box.gui_compare_list(wait)

    @tool("Remove a Compare entry", WINDOW)
    def gui_compare_remove(
        index: Annotated[int | None, Field(description="index from gui_compare_list")] = None,
        label: Annotated[str | None, Field(description="exact label")] = None,
        wait: Wait = 0.0,
    ) -> list:
        """Remove one agent comparison ('AI ...' label); the user's own comparisons are protected."""
        return box.gui_compare_remove(index, label, wait)

    @tool("Clear agent Compare entries", WINDOW)
    def gui_compare_clear(wait: Wait = 0.0) -> list:
        """Remove every agent comparison ('AI ...' labels) from the Compare tab; the user's own ones stay."""
        return box.gui_compare_clear(wait)

    @tool("Show a Compare view in the PoB window", WINDOW)
    def gui_compare_show(
        view: Annotated[Literal["summary", "tree", "skills", "items", "calcs", "config"] | None,
                        Field(description="Compare sub-tab to show; omit to keep the current one")] = None,
        index: Annotated[int | None, Field(description="entry to select, index from gui_compare_list")] = None,
        label: Annotated[str | None, Field(description="entry to select, exact label")] = None,
        wait: Wait = 0.0,
    ) -> dict:
        """Switch the PoB window to its Compare tab: a sub-tab (summary, tree, skills, items, calcs, config) and/or the
        comparison to select. Only changes what the window shows, not the build. Use it before gui_screenshot to
        check a proposal; Skills, Items and Config show only the differences by default."""
        return box.gui_compare_show(view, index, label, wait)

    @tool("Screenshot of the PoB window", READ)
    def gui_screenshot(wait: Wait = 0.0) -> list:
        """A JPEG screenshot of the PoB window (to check how a proposal or the UI looks), plus its file path."""
        path = box.gui_screenshot(wait)
        return [Image(path=path), TextContent(type="text", text=to_json({"path": str(path)}))]

    @tool("Text widths in the PoB window", READ)
    def gui_text_width(
        texts: Annotated[list[str], Field(description="texts to measure, e.g. Compare labels")],
        height: Annotated[int, Field(description="font height in px (Compare dropdowns: 16)", ge=6, le=64)] = 16,
        font: Annotated[Literal["VAR", "VAR BOLD", "FIXED"], Field(description="PoB font (dropdowns: VAR)")] = "VAR",
        wait: Wait = 0.0,
    ) -> dict:
        """Pixel widths of texts as the PoB window draws them (its own DrawStringWidth). Use it to check that a
        custom label lines up with the standard column-aligned ones; standard labels are aligned already."""
        return box.gui_text_width(texts, height, font, wait)

    server.toolbox = box  # type: ignore[attr-defined]
    return server


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pob2ai-mcp", description="MCP server for PoB2AI (Path of Building, PoE2)")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1", help="streamable-http: loopback address to bind")
    parser.add_argument("--port", type=int, default=8765, help="streamable-http: port (endpoint /mcp)")
    parser.add_argument("--gui-info", help="bridge info file of the PoB window (default: POB2AI_GUI_INFO or "
                                           "ai/.gui_bridge.json of this checkout)")
    args = parser.parse_args(argv)

    toolbox = Toolbox(gui_info_file=args.gui_info)
    server = build_server(toolbox)
    try:
        if args.transport == "stdio":
            server.run("stdio")
        else:
            if not _is_loopback(args.host):
                parser.error("the HTTP transport has no authentication: bind it to a loopback address only")
            from mcp.server.transport_security import TransportSecuritySettings

            security = TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"],
                allowed_origins=["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"],
            )
            server.run("streamable-http", host=args.host, port=args.port, transport_security=security)
    except KeyboardInterrupt:
        pass
    finally:
        toolbox.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
