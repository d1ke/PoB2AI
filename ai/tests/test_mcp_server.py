"""Tests for the agent toolbox (pob2ai.toolbox) and the MCP server around it (pob2ai.mcp_server).

- helpers: no dependencies;
- Toolbox on the real engine and on the bridge harness (the PoB window stand-in): need LuaJIT;
- the MCP layer (in-process client and a stdio end-to-end run): also need the MCP SDK (`pip install -e ".[mcp]"`).
Market data is synthetic (test_market.FakeNinja): no network.
"""

import asyncio
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

from pob2ai import decode_build_code
from pob2ai.market import Market
from pob2ai.paths import PobPathError, find_luajit
from pob2ai.toolbox import Toolbox, ToolboxError, clean_error, compact, compact_price, compact_summary

from test_gui_bridge import FIXTURE, HarnessTestCase, RING
from test_market import FakeNinja

try:
    find_luajit()
    HAVE_LUAJIT = True
except PobPathError:
    HAVE_LUAJIT = False

try:
    import mcp  # noqa: F401
    HAVE_MCP = True
except ImportError:
    HAVE_MCP = False

AI_DIR = Path(__file__).resolve().parents[1]
NEEDS_LUAJIT = unittest.skipUnless(HAVE_LUAJIT, "no PoB-compatible LuaJIT; run `python -m pob2ai setup`")
NEEDS_MCP = unittest.skipUnless(HAVE_MCP, "MCP SDK not installed; pip install -e \".[mcp]\"")


def fake_market_factory(tmp: str):
    ninja = FakeNinja()
    return lambda league=None: Market(league=league, cache_dir=tmp, fetch=ninja)


class FakeRunningEngine:
    running = True

    def start(self):
        return self

    def summary(self):
        return {"class": "Druid", "level": 26}  # uncut support gems up to level 2 drop by level 26

    def close(self):
        pass


class HelpersTest(unittest.TestCase):
    def test_compact_numbers(self):
        self.assertEqual(compact({"a": 75.79614368987, "b": [1.0, 2.5, float("inf")], "c": "x", "d": True}),
                         {"a": 75.7961, "b": [1, 2.5, None], "c": "x", "d": True})
        self.assertEqual(compact(123456789.123), 123457000)

    def test_clean_error(self):
        message = "...trees\\x\\ai\\pob2ai\\lua\\methods.lua:175: unknown passive node: Nope\nstack traceback: ..."
        self.assertEqual(clean_error(message), "unknown passive node: Nope")
        self.assertEqual(clean_error("plain message"), "plain message")

    def test_compact_summary(self):
        summary = {
            "class": "Druid", "level": 26, "ascendancy": None, "mainSocketGroup": 1,
            "socketGroups": [{"index": 1, "label": "Shred", "main": True, "enabled": True, "gems": [
                {"name": "Shred", "level": 8, "quality": 0, "support": False, "enabled": True},
                {"name": "Life Leech I", "level": 1, "quality": 0, "support": True, "enabled": False}]}],
            "items": {"Ring 1": {"name": "Demon Loop, Iron Ring", "rarity": "RARE", "baseName": "Iron Ring", "levelReq": 10,
                                 "requirements": {"level": 10}, "enchants": [], "runes": [], "raw": "Rarity: Rare...",
                                 "implicits": [{"line": "Adds 1 to 4 Physical Damage", "supported": True}],
                                 "explicits": [{"line": "Odd thing", "supported": False}]}},
            "tree": {"keystones": [], "notables": ["Bestial Rage"], "pointsUsed": 31},
        }
        out = compact_summary(summary)
        self.assertNotIn("ascendancy", out)
        self.assertEqual(out["skills"][0]["gems"], [{"name": "Shred", "level": 8},
                                                    {"name": "Life Leech I", "level": 1, "support": True, "enabled": False}])
        ring = out["items"]["Ring 1"]
        self.assertEqual(ring["explicits"], ["Odd thing (not supported by PoB)"])
        self.assertNotIn("raw", ring)
        self.assertNotIn("requirements", ring)  # only the level, which levelReq already says
        self.assertEqual(out["tree"], {"notables": ["Bestial Rage"], "pointsUsed": 31})
        self.assertEqual(compact_summary(summary, raw_items=True)["items"]["Ring 1"]["raw"], "Rarity: Rare...")

    def test_compact_price(self):
        self.assertIsNone(compact_price(None))
        self.assertEqual(compact_price({"divine": 1.5, "exalted": 150.0, "listings": 3, "low_confidence": True, "name": "x"}),
                         {"divine": 1.5, "exalted": 150, "listings": 3, "lowConfidence": True})

    def test_market_tools_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Toolbox(market_factory=fake_market_factory(tmp))
            out = box.price(["Astramentis", "Exalted Orb", "Nothing Like It"])
            self.assertEqual(out["league"], "Test League")
            self.assertEqual(out["prices"]["Astramentis"], {"divine": 1.5, "exalted": 150, "listings": 70})
            self.assertEqual(out["prices"]["Exalted Orb"]["exalted"], 1)
            self.assertIsNone(out["prices"]["Nothing Like It"])
            self.assertEqual(box.rates()["perDivine"], {"exalted": 100, "chaos": 20})
            self.assertIs(box.market(), box.market())  # one Market per league until it gets old

    def test_support_filter(self):
        from unittest import mock

        rows = [
            {"gem": "Cuttable II", "uncutTier": 2, "lineage": False, "gain": 5},
            {"gem": "High Tier", "uncutTier": 5, "lineage": False, "gain": 4},
            {"gem": "Lineage Gem", "uncutTier": None, "lineage": True, "gain": 3},
            {"gem": "Bleed III", "uncutTier": None, "lineage": False, "gain": 2},
        ]
        fake = {"skill": "Shred", "group": 1, "base": {}, "current": [], "rows": rows}
        box = Toolbox(engine_factory=FakeRunningEngine)
        box.loaded = {"source": "test"}
        with mock.patch("pob2ai.toolbox.advisor.rank_supports", return_value=fake):
            gems = lambda **kw: [r["gem"] for r in box.rank_supports(prices=False, **kw)["rows"]]
            # Default: what drops at the build's level (first character in a league); lineage gems are bought
            by_level = box.rank_supports(prices=False)
            self.assertEqual(by_level["maxUncutTier"], 2)
            self.assertIn("first character", by_level["note"])
            self.assertEqual([r["gem"] for r in by_level["rows"]], ["Cuttable II", "Lineage Gem"])
            self.assertEqual(gems(max_uncut_tier=None), ["Cuttable II", "Lineage Gem"])  # null = by level too
            # Later characters in a league: any tier
            self.assertEqual(gems(max_uncut_tier=5), ["Cuttable II", "High Tier", "Lineage Gem"])
            self.assertEqual(gems(max_uncut_tier="5"), ["Cuttable II", "High Tier", "Lineage Gem"])
            self.assertEqual(gems(max_uncut_tier=2, include_lineage=False), ["Cuttable II"])
            everything = box.rank_supports(prices=False, max_uncut_tier="any")
            self.assertIsNone(everything["maxUncutTier"])
            self.assertEqual(len(everything["rows"]), 4)
            self.assertIn("availability", everything["rows"][3])  # not in the cutting window: flagged
            for bad in (0, 6, "high"):
                with self.subTest(bad=bad), self.assertRaises(ToolboxError):
                    box.rank_supports(prices=False, max_uncut_tier=bad)

    def test_no_build_and_bad_input(self):
        box = Toolbox(engine_factory=lambda: self.fail("the engine must not start"))
        with self.assertRaises(ToolboxError) as ctx:
            box.stats()
        self.assertIn("load_build", str(ctx.exception))
        with self.assertRaises(ToolboxError):
            box.load_build(build="x", path="y")
        with self.assertRaises(ToolboxError):
            box.what_if([])


@NEEDS_LUAJIT
class ToolboxEngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.box = Toolbox(market_factory=fake_market_factory(cls.tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls.box.close()
        cls.tmp.cleanup()

    def setUp(self):
        self.loaded = self.box.load_build(path=str(FIXTURE))

    def test_load_build(self):
        self.assertEqual(self.loaded["summary"]["class"], "Druid")
        self.assertEqual(self.loaded["summary"]["level"], 26)
        self.assertIn("CombinedDPS", self.loaded["stats"])
        # the same build as a build code
        code = self.box.export_build()["code"]
        self.assertIn("PathOfBuilding2", decode_build_code(code))
        again = self.box.load_build(build=code)
        self.assertEqual(again["loaded"]["source"], "build code")
        self.assertEqual(again["stats"], self.loaded["stats"])

    def test_stats_and_summary(self):
        stats = self.box.stats(["CombinedDPS", "Life"])
        self.assertEqual(set(stats), {"CombinedDPS", "Life"})
        self.assertIn("TotalEHP", self.box.stats())
        self.assertGreater(len(self.box.stats(all_fields=True)), 100)
        summary = self.box.summary()
        self.assertTrue(all("raw" not in item for item in summary["items"].values()))
        self.assertIn("raw", self.box.summary(raw_items=True)["items"]["Ring 1"])

    def test_what_if(self):
        before = self.box.stats(["Life", "FireResist"])
        out = self.box.what_if([
            {"label": "ring", "item": {"raw": RING, "slot": "Ring 1"}},
            {"label": "unique", "item": {"unique": "Andvarius", "slot": "Ring 1"}},
            {"label": "bad node", "add_nodes": ["No Such Node"]},
            {"label": "bad unique", "item": {"unique": "No Such Unique"}},
        ], fields=["Life", "FireResist"])
        ring, unique, bad_node, bad_unique = out["variants"]
        self.assertGreater(ring["delta"]["Life"], 0)
        self.assertEqual(unique["info"]["item"], "Andvarius, Gold Ring")
        self.assertEqual(bad_node["error"], "unknown passive node: No Such Node")
        self.assertIn("unknown unique", bad_unique["error"])
        self.assertEqual(self.box.stats(["Life", "FireResist"]), before)  # nothing changed

    def test_apply_changes_is_all_or_nothing(self):
        before = self.box.export_build("xml")["xml"]
        with self.assertRaises(ToolboxError) as ctx:
            self.box.apply_changes([{"item": {"raw": RING, "slot": "Ring 1"}}, {"add_nodes": ["No Such Node"]}])
        self.assertIn("change 2 failed", str(ctx.exception))
        self.assertEqual(self.box.export_build("xml")["xml"], before)
        out = self.box.apply_changes([{"item": {"raw": RING, "slot": "Ring 1"}}, {"level": 30}], fields=["Life"])
        self.assertEqual(out["applied"], 2)
        self.assertGreater(out["delta"]["Life"], 0)
        self.assertEqual(self.box.summary()["level"], 30)

    def test_config(self):
        out = self.box.set_config({"resistancePenalty": -20})
        self.assertEqual(out["config"], {"resistancePenalty": -20})
        self.assertGreater(out["delta"]["FireResist"], 0)
        self.assertEqual(self.box.get_config(["resistancePenalty"])["values"], {"resistancePenalty": -20})

    def test_new_build_from_scratch(self):
        out = self.box.new_build("Witch", level=60)
        self.assertEqual((out["summary"]["class"], out["summary"]["level"]), ("Witch", 60))
        out = self.box.apply_changes([{"skill": "Fireball 20/0  1", "main_skill": 1}], fields=["CombinedDPS"])
        self.assertGreater(out["delta"]["CombinedDPS"], 0)

    def test_search(self):
        rings = self.box.search_uniques(item_type="Ring", limit=3)
        self.assertEqual(len(rings), 3)
        self.assertTrue(all(r["type"] == "Ring" and "raw" not in r for r in rings))
        nodes = self.box.find_nodes(node_type="Notable", reachable=True, allocated=True, limit=50)
        self.assertIn("Bestial Rage", [n["name"] for n in nodes])

    def test_advice(self):
        nodes = self.box.rank_nodes(max_points=2, top=3)
        self.assertLessEqual(len(nodes["best"]), 3)
        self.assertTrue(all(n["points"] <= 2 and "stats" in n for n in nodes["best"]))
        uniques = self.box.rank_uniques(slots=["Amulet"], top=2)
        self.assertEqual(uniques["league"], "Test League")
        best = {r["name"]: r for r in uniques["best"]}
        if "Astramentis, Stellar Amulet" in best:  # priced by the fake poe.ninja
            self.assertEqual(best["Astramentis, Stellar Amulet"]["price"]["divine"], 1.5)
        affixes = self.box.rank_affixes("Ring 1", top=3)
        self.assertEqual(len(affixes["rows"]), 3)
        self.assertTrue(all("stats" not in r for r in affixes["rows"]))

    def test_supports(self):
        before = (self.box.summary(), self.box.stats())
        out = self.box.rank_supports(top=50, prices=False)
        self.assertEqual(out["skill"], "Shred")
        # By default only tiers that drop at the character's level (Druid 26: up to 2) and lineage gems
        self.assertEqual(out["maxUncutTier"], 2)
        self.assertTrue(all(r.get("lineage") or 1 <= r["uncutTier"] <= 2 for r in out["rows"]))
        self.assertTrue(any(not r.get("lineage") for r in out["rows"]))
        later = self.box.rank_supports(top=500, prices=False, max_uncut_tier=5, include_lineage=False)
        self.assertTrue(any(r["uncutTier"] > 2 for r in later["rows"]))
        plan = self.box.best_support_set(max_swaps=1, prices=False)
        self.assertEqual(plan["maxUncutTier"], 2)
        self.assertLessEqual(len(plan["changes"]), 1)
        self.assertEqual((self.box.summary(), self.box.stats()), before)  # planned on a copy


@NEEDS_LUAJIT
class ToolboxWindowTest(HarnessTestCase):
    """Window tools against the bridge harness (the bridge inside a headless PoB acting as the window)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.box = Toolbox(gui_info_file=cls.info_file, market_factory=fake_market_factory(cls.tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls.box.close()
        super().tearDownClass()

    def tearDown(self):
        self.gui.compare_clear()

    def test_gui_info_and_copy(self):
        info = self.box.gui_info()
        self.assertTrue(info["connected"])
        self.assertEqual((info["build"]["class"], info["build"]["level"]), ("Druid", 26))
        self.assertIn("My own comparison", [e["label"] for e in info["compare"]])
        loaded = self.box.load_build(from_window=True)
        self.assertEqual(loaded["loaded"]["source"], "window")
        self.assertEqual(loaded["stats"]["Life"], info["stats"]["Life"])

    def test_propose_standard_label(self):
        out = self.box.gui_propose(comment="life and fire res ring", price=0.05,
                                   changes=[{"item": {"raw": RING, "slot": "Ring 1"}}],
                                   expect_class="Druid", expect_level=26)
        # 0.05 div at the fake 100 ex/div; the price and percentages are padded into columns
        self.assertRegex(out["label"], r"^AI \[      5 ex\] +[+-]\d+% DPS; +[+-]\d+% EHP; life and fire res ring$")
        self.assertGreater(out["delta"]["Life"], 0)
        entries = self.box.gui_compare_list()
        self.assertIn(out["label"], [e["label"] for e in entries if e["ai"]])
        remaining = self.box.gui_compare_remove(label=out["label"])
        self.assertNotIn(out["label"], [e["label"] for e in remaining])

    def test_guards(self):
        before = self.gui.compare_list()
        with self.assertRaises(Exception) as ctx:
            self.box.gui_propose(comment="ring", changes=[{"item": {"raw": RING}}], expect_class="Witch")
        self.assertIn("does not match", str(ctx.exception))
        with self.assertRaises(ValueError):  # PoB fonts are ASCII-only
            self.box.gui_propose(comment="кольцо", changes=[{"item": {"raw": RING}}])
        with self.assertRaises(ToolboxError):
            self.box.gui_propose(comment="nothing", changes=[])
        self.assertEqual(self.gui.compare_list(), before)
        user = next(e for e in before if not e["ai"])
        with self.assertRaises(Exception):
            self.box.gui_compare_remove(index=user["index"])

    def test_propose_keeps_working_build(self):
        self.box.new_build("Witch", level=60)
        self.box.apply_changes([{"skill": "Fireball 20/0  1", "main_skill": 1}])
        working = self.box.stats(["CombinedDPS", "Life"])
        out = self.box.gui_propose_batch([
            {"comment": "ring one", "price": 0, "changes": [{"item": {"raw": RING, "slot": "Ring 1"}}]},
            {"comment": "bad unique", "changes": [{"item": {"unique": "No Such Unique"}}]},
            {"comment": "ring two", "changes": [{"item": {"raw": RING, "slot": "Ring 2"}}]},
        ], expect_class="Druid")
        self.assertEqual(out["added"], 2)
        self.assertTrue(out["results"][0]["label"].startswith("AI [      0 ex] "), out["results"][0]["label"])
        self.assertIn("unknown unique", out["results"][1]["error"])
        # The server's own working build (the Witch) is back after proposing from the window's build
        self.assertEqual(self.box.summary()["class"], "Witch")
        self.assertEqual(self.box.stats(["CombinedDPS", "Life"]), working)
        # A planned build shown as it is: the label compares it with the open Druid
        planned = self.box.gui_propose(comment="witch plan", source="headless", price=None)
        self.assertTrue(planned["label"].startswith("AI [      ? ex] "), planned["label"])
        # replace=true swaps the earlier agent proposals for the new set; the user's comparison stays
        self.box.gui_propose_batch([{"comment": "only one", "changes": [{"item": {"raw": RING}}]}], replace=True)
        labels = [e["label"] for e in self.box.gui_compare_list()]
        self.assertEqual([l for l in labels if l.startswith("AI")], [l for l in labels if l.endswith("only one")])
        self.assertIn("My own comparison", labels)

    def test_compare_show(self):
        added = self.box.gui_propose_batch([{"comment": "show me", "changes": [{"item": {"raw": RING}}]}])
        label = added["results"][0]["label"]
        shown = self.box.gui_compare_show(view="items", label=label)
        self.assertEqual((shown["view"], shown["label"]), ("items", label))
        self.assertEqual(self.box.gui_compare_show(view="skills")["view"], "skills")
        with self.assertRaises(ToolboxError):
            self.box.gui_compare_show(index=1, label=label)

    def test_text_width(self):
        out = self.box.gui_text_width(["AI [      5 ex]", "x"])
        self.assertEqual((out["height"], out["font"]), (16, "VAR"))
        self.assertEqual([w["text"] for w in out["widths"]], ["AI [      5 ex]", "x"])
        self.assertTrue(all(isinstance(w["width"], int) for w in out["widths"]))  # the harness has no real font

    def test_open_build_refuses_unsaved(self):
        with self.assertRaises(ToolboxError) as ctx:
            self.box.gui_open_build(path=str(FIXTURE))
        self.assertIn("save the open build", str(ctx.exception))
        self.assertEqual(self.gui.summary()["class"], "Druid")

    def test_unreachable_window(self):
        box = Toolbox(gui_info_file=Path(self.tmp.name) / "missing.json")
        self.assertFalse(box.gui_info()["connected"])
        with self.assertRaises(ToolboxError) as ctx:
            box.gui_compare_list()
        self.assertIn("start PoB", str(ctx.exception))


EXPECTED_TOOLS = {
    "load_build", "new_build", "summary", "stats", "get_config", "set_config", "what_if", "apply_changes",
    "export_build", "search_uniques", "find_nodes", "rank_uniques", "rank_nodes", "rank_supports",
    "best_support_set", "rank_affixes", "price", "rates", "exalt_odds", "gui_info", "gui_open_build",
    "gui_propose", "gui_propose_batch", "gui_compare_list", "gui_compare_remove", "gui_compare_clear",
    "gui_screenshot", "gui_text_width", "gui_compare_show", "skill_breakdown",
}
# A 1x1 JPEG
TINY_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c"
    "20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f0000010501010101010100"
    "000000000000000102030405060708090a0bffda0008010100003f00d2cf20ffd9")


@NEEDS_MCP
class McpServerTest(unittest.TestCase):
    """The MCP layer through the SDK's in-process client."""

    def call(self, coro_fn):
        from mcp import Client
        from pob2ai.mcp_server import build_server

        async def run():
            async with Client(build_server(self.box)) as client:
                return await coro_fn(client)
        return asyncio.run(run())

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.box = Toolbox(engine_factory=lambda: self.fail("the engine must not start"),
                           gui_info_file=Path(self.tmp.name) / "missing.json", market_factory=fake_market_factory(self.tmp.name))

    def tearDown(self):
        self.box.close()
        self.tmp.cleanup()

    def test_tools_and_schemas(self):
        tools = {t.name: t for t in self.call(lambda c: c.list_tools()).tools}
        self.assertEqual(set(tools), EXPECTED_TOOLS)
        for tool in tools.values():
            self.assertTrue(tool.description, tool.name)
            self.assertTrue(tool.title, tool.name)
        variant = tools["what_if"].input_schema["$defs"]["Variant"]["properties"]
        self.assertEqual(set(variant), {"label", "item", "add_nodes", "remove_nodes"})
        self.assertIn("comment", tools["gui_propose"].input_schema["properties"])
        self.assertTrue(tools["stats"].annotations.read_only_hint)
        self.assertTrue(tools["gui_open_build"].annotations.destructive_hint)
        for name in ("rank_supports", "best_support_set"):
            tier = tools[name].input_schema["properties"]["max_uncut_tier"]
            self.assertEqual(tier["default"], "level")
            self.assertIn("first character", tier["description"].lower())

    def test_results_and_errors(self):
        async def run(client):
            prices = await client.call_tool("price", {"names": ["Astramentis"]})
            no_build = await client.call_tool("stats", {})
            no_window = await client.call_tool("gui_info", {})
            return prices, no_build, no_window

        prices, no_build, no_window = self.call(run)
        self.assertFalse(prices.is_error)
        text = prices.content[0].text
        self.assertNotIn("\n", text)  # compact JSON
        self.assertEqual(json.loads(text)["prices"]["Astramentis"]["divine"], 1.5)
        self.assertTrue(no_build.is_error)
        self.assertIn("load_build", no_build.content[0].text)
        self.assertFalse(json.loads(no_window.content[0].text)["connected"])

    def test_screenshot_is_an_image(self):
        shot = Path(self.tmp.name) / "shot.jpg"
        shot.write_bytes(TINY_JPEG)
        self.box.gui_screenshot = lambda wait=0.0: shot  # no window in tests
        result = self.call(lambda c: c.call_tool("gui_screenshot", {}))
        self.assertFalse(result.is_error)
        image, text = result.content
        self.assertEqual((image.type, image.mime_type), ("image", "image/jpeg"))
        self.assertEqual(json.loads(text.text)["path"], str(shot))


@NEEDS_MCP
@NEEDS_LUAJIT
class McpStdioTest(HarnessTestCase):
    """End to end: `python -m pob2ai.mcp_server` over stdio, with the bridge harness as the PoB window."""

    def test_stdio_session(self):
        from mcp import Client, StdioServerParameters

        params = StdioServerParameters(
            command=sys.executable, args=["-m", "pob2ai.mcp_server", "--gui-info", str(self.info_file)],
            cwd=str(AI_DIR),
        )

        async def run():
            async with Client(params, read_timeout_seconds=300) as client:
                names = {t.name for t in (await client.list_tools()).tools}
                loaded = await client.call_tool("load_build", {"path": str(FIXTURE)})
                what_if = await client.call_tool("what_if", {
                    "variants": [{"label": "ring", "item": {"raw": RING, "slot": "Ring 1"}}], "fields": ["Life"]})
                window = await client.call_tool("gui_info", {})
                proposal = await client.call_tool("gui_propose", {
                    "comment": "stdio ring", "price": 0, "changes": [{"item": {"raw": RING, "slot": "Ring 1"}}],
                    "expect_class": "Druid", "show": False})
                cleared = await client.call_tool("gui_compare_clear", {})
                return names, loaded, what_if, window, proposal, cleared

        names, loaded, what_if, window, proposal, cleared = asyncio.run(run())
        self.assertEqual(names, EXPECTED_TOOLS)
        self.assertFalse(loaded.is_error, loaded.content)
        self.assertEqual(json.loads(loaded.content[0].text)["summary"]["class"], "Druid")
        self.assertGreater(json.loads(what_if.content[0].text)["variants"][0]["delta"]["Life"], 0)
        self.assertTrue(json.loads(window.content[0].text)["connected"])
        self.assertFalse(proposal.is_error, proposal.content)
        label = json.loads(proposal.content[0].text)["label"]
        # 0 ex with poe.ninja's rate, "0.0 div" when the server has no rate (offline, empty cache)
        self.assertTrue(re.fullmatch(r"AI \[(      0 ex|0\.0 div)\] +[+-]\d+% DPS; +[+-]\d+% EHP; stdio ring", label), label)
        self.assertNotIn(label, [e["label"] for e in json.loads(cleared.content[0].text)])


if __name__ == "__main__":
    unittest.main()
