"""Integration tests against the real PoB engine (skipped when no compatible LuaJIT is set up)."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pob2ai import PobEngine, PobEngineError, decode_build_code
from pob2ai.paths import PobPathError, find_luajit

try:
    find_luajit()
    HAVE_LUAJIT = True
except PobPathError:
    HAVE_LUAJIT = False

RING = """Rarity: Rare
Test Band
Ruby Ring
+60 to maximum Life
25% increased Spell Damage"""

AI_DIR = Path(__file__).resolve().parents[1]


@unittest.skipUnless(HAVE_LUAJIT, "no PoB-compatible LuaJIT; run `python -m pob2ai setup`")
class EngineTest(unittest.TestCase):
    pob: PobEngine

    @classmethod
    def setUpClass(cls):
        cls.pob = PobEngine().start()

    @classmethod
    def tearDownClass(cls):
        cls.pob.close()

    def setUp(self):
        # Every test starts from the same small build: level 60 Witch with Fireball as main skill
        self.pob.new_build("Witch", level=60)
        self.pob.add_skill("Fireball 20/0  1", main=True)

    def test_info(self):
        info = self.pob.info
        self.assertEqual(info["treeVersion"], "1_0")
        self.assertIn("CombinedDPS", info["defaultStatFields"])

    def test_new_build_summary(self):
        summary = self.pob.summary()
        self.assertEqual(summary["class"], "Witch")
        self.assertEqual(summary["level"], 60)
        self.assertEqual(summary["socketGroups"][0]["gems"][0]["name"], "Fireball")
        self.assertTrue(summary["socketGroups"][0]["main"])

    def test_ascendancy(self):
        summary = self.pob.new_build("Witch", ascendancy="Infernalist", level=80)
        self.assertEqual(summary["ascendancy"], "Infernalist")
        with self.assertRaises(PobEngineError):
            self.pob.new_build("Witch", ascendancy="Not An Ascendancy")

    def test_stats(self):
        stats = self.pob.stats(["CombinedDPS", "Life", "FireResist"])
        self.assertEqual(set(stats), {"CombinedDPS", "Life", "FireResist"})
        self.assertGreater(stats["CombinedDPS"], 0)
        everything = self.pob.stats("all")
        self.assertGreater(len(everything), 100)
        default = self.pob.stats()
        self.assertIn("TotalEHP", default)

    def test_what_if_item_does_not_change_build(self):
        before = self.pob.stats(["CombinedDPS", "Life"])
        result = self.pob.what_if([{"label": "ring", "item": {"raw": RING}}], ["CombinedDPS", "Life"])
        self.assertEqual(result["base"], before)
        variant = result["variants"][0]
        self.assertEqual(variant["label"], "ring")
        self.assertEqual(variant["info"]["slot"], "Ring 1")
        self.assertGreater(variant["delta"]["Life"], 0)
        self.assertGreater(variant["delta"]["CombinedDPS"], 0)
        self.assertEqual(self.pob.stats(["CombinedDPS", "Life"]), before)

    def test_what_if_matches_real_equip(self):
        predicted = self.pob.what_if([{"item": {"raw": RING, "slot": "Ring 2"}}], ["CombinedDPS", "Life"])
        self.pob.equip_item(RING, slot="Ring 2")
        actual = self.pob.stats(["CombinedDPS", "Life"])
        for field in ("CombinedDPS", "Life"):
            self.assertAlmostEqual(predicted["variants"][0]["stats"][field], actual[field], places=6)
        self.assertIn("Ring 2", self.pob.summary()["items"])

    def test_what_if_nodes(self):
        notable = self.pob.find_nodes(node_type="Notable", reachable=True, limit=1)[0]
        result = self.pob.what_if([{"label": "notable", "add_nodes": [notable["id"]]}])
        variant = result["variants"][0]
        self.assertNotIn("error", variant)
        self.assertEqual(variant["info"]["pointsCost"], notable["pathLength"])

        self.pob.allocate_nodes([notable["id"]])
        self.assertIn(notable["name"], self.pob.summary()["tree"]["notables"])
        removal = self.pob.what_if([{"remove_nodes": [notable["id"]]}])["variants"][0]
        self.assertGreaterEqual(removal["info"]["pointsFreed"], 1)
        self.pob.deallocate_nodes([notable["id"]])
        self.assertNotIn(notable["name"], self.pob.summary()["tree"]["notables"])

    def test_unchanged_stats_give_empty_object(self):
        # An empty Lua table must still arrive as a JSON object, not a list
        result = self.pob.what_if([{"remove_nodes": []}], ["CombinedDPS"])
        self.assertEqual(result["variants"][0]["delta"], {})
        self.assertEqual(self.pob.stats(["NoSuchStatField"]), {})
        self.assertEqual(self.pob.new_build()["items"], {})

    def test_variant_errors_are_isolated(self):
        result = self.pob.what_if([
            {"label": "bad node", "add_nodes": ["No Such Node Anywhere"]},
            {"label": "bad slot", "item": {"raw": RING, "slot": "Helmet"}},
            {"label": "good", "item": {"raw": RING}},
        ])
        bad_node, bad_slot, good = result["variants"]
        self.assertIn("unknown passive node", bad_node["error"])
        self.assertIn("not valid for slot", bad_slot["error"])
        self.assertIn("stats", good)

    def test_engine_survives_errors(self):
        with self.assertRaises(PobEngineError):
            self.pob.call("no_such_method")
        with self.assertRaises(PobEngineError):
            self.pob.equip_item("Rarity: Rare\nThing\nNot A Real Base Type")
        self.assertTrue(self.pob.running)
        self.assertGreater(self.pob.stats(["Life"])["Life"], 0)

    def test_export_roundtrip(self):
        self.pob.equip_item(RING)
        before = self.pob.stats(["CombinedDPS", "Life", "Mana"])
        code = self.pob.export_code()
        self.assertIn("PathOfBuilding2", decode_build_code(code))
        self.pob.new_build()
        summary = self.pob.load_build(code=code)
        self.assertEqual(summary["class"], "Witch")
        self.assertEqual(summary["level"], 60)
        after = self.pob.stats(["CombinedDPS", "Life", "Mana"])
        for field, value in before.items():
            self.assertAlmostEqual(after[field], value, places=6)

    def test_search_uniques(self):
        found = self.pob.search_uniques("Andvarius")
        self.assertEqual(found[0]["name"], "Andvarius, Gold Ring")
        self.assertEqual(found[0]["type"], "Ring")
        rings = self.pob.search_uniques(item_type="Ring", limit=500)
        self.assertTrue(rings and all(item["type"] == "Ring" for item in rings))
        limited = self.pob.search_uniques(item_type="Ring", limit=3)
        self.assertEqual(len(limited), 3)
        with_raw = self.pob.search_uniques("Andvarius", raw=True)[0]
        what_if = self.pob.what_if([{"item": {"raw": with_raw["raw"]}}])
        self.assertNotIn("error", what_if["variants"][0])


@unittest.skipUnless(HAVE_LUAJIT, "no PoB-compatible LuaJIT; run `python -m pob2ai setup`")
class RealBuildTest(unittest.TestCase):
    """A real level 26 Druid imported from the game (tests/fixtures, character hash removed)."""

    FIXTURE = Path(__file__).resolve().parent / "fixtures" / "druid_lvl26_2026-12-13.xml"

    @classmethod
    def setUpClass(cls):
        cls.pob = PobEngine().start()

    @classmethod
    def tearDownClass(cls):
        cls.pob.close()

    def setUp(self):
        self.summary = self.pob.load_build(path=self.FIXTURE)

    def test_summary(self):
        s = self.summary
        self.assertEqual((s["class"], s["level"]), ("Druid", 26))
        main = next(g for g in s["socketGroups"] if g["main"])
        self.assertEqual(main["gems"][0]["name"], "Shred")
        self.assertIn("Weapon 1", s["items"])
        self.assertIn("Bestial Rage", s["tree"]["notables"])

    def test_stats_and_what_if(self):
        stats = self.pob.stats(["CombinedDPS", "Life"])
        self.assertGreater(stats["CombinedDPS"], 0)
        self.assertGreater(stats["Life"], 0)
        result = self.pob.what_if([{"label": n, "remove_nodes": [n]} for n in self.summary["tree"]["notables"]])
        for variant in result["variants"]:
            self.assertNotIn("error", variant, variant["label"])
            self.assertGreaterEqual(variant["info"]["pointsFreed"], 1)

    def test_config(self):
        # The build does not set it, so PoB fills in its default: the endgame penalty
        cfg = self.pob.get_config(["resistancePenalty"])
        self.assertEqual({**cfg["defaults"], **cfg["values"]}["resistancePenalty"], -60)
        before = self.pob.stats(["FireResist"])["FireResist"]
        updated = self.pob.set_config(resistancePenalty=-20)
        self.assertEqual(updated["values"]["resistancePenalty"], -20)
        self.assertEqual(self.pob.stats(["FireResist"])["FireResist"], before + 40)

    def test_uniques_for_level(self):
        usable = self.pob.search_uniques(item_type="Ring", max_level=True, limit=500)
        self.assertTrue(usable)
        for item in usable:
            self.assertLessEqual(item["requirements"].get("level", 0), 26, item["name"])
        everything = self.pob.search_uniques(item_type="Ring", limit=500)
        self.assertGreater(len(everything), len(usable))

    def test_advisor_rankings(self):
        from pob2ai.advisor import rank_nodes, rank_uniques

        rings = rank_uniques(self.pob, slots=["Ring 1"])
        self.assertTrue(rings)
        dps = [r["delta"].get("CombinedDPS", 0) for r in rings]
        self.assertEqual(dps, sorted(dps, reverse=True))
        self.assertTrue(all(r["usable"] and r["slot"] == "Ring 1" for r in rings))
        nodes = rank_nodes(self.pob, max_points=3)
        self.assertTrue(nodes)
        self.assertTrue(all(1 <= n["points"] <= 3 for n in nodes))
        per_point = [n["perPoint"] for n in nodes]
        self.assertEqual(per_point, sorted(per_point, reverse=True))
        # The build itself is unchanged by the searches
        self.assertEqual(self.pob.summary()["tree"]["pointsUsed"], self.summary["tree"]["pointsUsed"])

    def test_advisor_with_prices(self):
        from pob2ai.advisor import best_value, rank_uniques
        from test_market import FixedMarket

        plain = rank_uniques(self.pob, slots=["Ring 1", "Ring 2"])
        top = plain[0]["name"].split(", ")[0]
        market = FixedMarket({top: 50.0})
        priced = rank_uniques(self.pob, slots=["Ring 1", "Ring 2"], market=market)
        self.assertEqual(len(priced), len(plain))
        top_rows = [r for r in priced if r["name"].startswith(top)]
        self.assertTrue(all(r["price"]["divine"] == 50.0 and r["gainPerDivine"] > 0 for r in top_rows))
        unpriced = [r for r in priced if not r["name"].startswith(top)]
        self.assertTrue(all(r["price"] is None and r["gainPerDivine"] is None for r in unpriced))
        # Budget drops priced items above it, keeps unpriced ones
        cheap = rank_uniques(self.pob, slots=["Ring 1", "Ring 2"], market=market, budget=10)
        self.assertFalse(any(r["name"].startswith(top) for r in cheap))
        self.assertEqual(len(cheap), len(unpriced))
        self.assertEqual([r["name"] for r in best_value(priced)], [r["name"] for r in top_rows][:10])

    def test_support_ranking_and_gem_swap(self):
        from pob2ai.advisor import rank_supports

        raw = self.pob.rank_supports(fields=["CombinedDPS"])
        self.assertEqual(raw["skill"], "Shred")
        self.assertEqual({c["gem"] for c in raw["current"]}, {"Life Leech I", "Crescendo I"})
        families = {c["family"]: c["index"] for c in raw["current"]}
        for row in raw["rows"]:
            # One support per family: a gem of a family already in the group only replaces that gem
            if row.get("family") in families:
                self.assertEqual((row["action"], row["index"]), ("replace", families[row["family"]]), row["gem"])
        # By default only tiers that drop at the character's level (Druid 26: uncut support gems up to level 2)
        by_level = rank_supports(self.pob)
        self.assertEqual(by_level["maxUncutTier"], 2)
        self.assertTrue(by_level["rows"])
        self.assertTrue(all(r["uncutTier"] is not None and r["uncutTier"] <= 2 for r in by_level["rows"]))
        ranked = rank_supports(self.pob, max_uncut_tier=None)
        self.assertIsNone(ranked["maxUncutTier"])
        gains = [r["replaceGain"] for r in ranked["rows"] if r["replaceGain"] is not None]
        self.assertEqual(gains, sorted(gains, reverse=True))
        bleed = next(r for r in ranked["rows"] if r["gem"] == "Bleed III")
        predicted = bleed["bestReplace"]["delta"]["CombinedDPS"]
        before = self.pob.stats(["CombinedDPS"])["CombinedDPS"]
        # The searches leave the build as it was
        self.assertEqual([g["name"] for g in self.pob.summary()["socketGroups"][0]["gems"]],
                         ["Shred", "Life Leech I", "Crescendo I"])
        group = self.pob.replace_gem("Bleed III", replaces=bleed["bestReplace"]["replaces"])
        self.assertIn("Bleed III", [g["name"] for g in group["gems"]])
        self.assertAlmostEqual(self.pob.stats(["CombinedDPS"])["CombinedDPS"] - before, predicted, places=6)

    def test_affix_values_and_added_mod(self):
        from pob2ai.advisor import rank_affixes

        result = rank_affixes(self.pob, "Weapon 1")
        counts = result["affixCounts"]
        self.assertLessEqual(counts["Prefix"], 3)
        self.assertLessEqual(counts["Suffix"], 3)
        dps = [r["delta"].get("CombinedDPS", 0) for r in result["rows"]]
        self.assertEqual(dps, sorted(dps, reverse=True))
        top = result["rows"][0]
        self.assertLessEqual(top["level"], result["itemLevel"])
        before = self.pob.stats(["CombinedDPS"])["CombinedDPS"]
        self.pob.add_item_mod("Weapon 1", top["lines"])
        gained = self.pob.stats(["CombinedDPS"])["CombinedDPS"] - before
        self.assertAlmostEqual(gained, top["delta"]["CombinedDPS"], delta=abs(top["delta"]["CombinedDPS"]) * 0.05)
        # A fresh base can be evaluated too (no item needed in the slot)
        fresh = self.pob.affix_values("Ring 1", base="Ruby Ring", item_level=60, fields=["Life"])
        self.assertTrue(fresh["rows"])
        self.assertEqual(fresh["itemLevel"], 60)

    def test_exalt_odds(self):
        from pob2ai.crafting import exalt_odds

        pool = self.pob.affix_values("Weapon 1", tiers="all", calc=False)

        class FakeDB:
            """poe2db stand-in built from PoB's own pool: every mod weight 1000, lightning 500."""
            def page(self, name):
                assert name == "Talismans"
                return {"normal": [
                    {"name": m["affix"], "level": m["level"], "type": m["type"], "families": [m["group"]],
                     "weight": 500 if m["group"] == "LocalLightningDamage" else 1000, "text": ""}
                    for m in pool["rows"]]}

        odds = exalt_odds(self.pob, "Weapon 1", db=FakeDB(), metric="CombinedDPS", targets=["LocalLightningDamage"])
        self.assertEqual(odds["free"], {"Prefix": 2, "Suffix": 1})
        self.assertAlmostEqual(sum(m["probability"] for m in odds["mods"]), 1.0, places=9)
        self.assertFalse(any(m.get("groupTaken") for m in odds["mods"]))
        light = [m for m in odds["mods"] if m["group"] == "LocalLightningDamage"]
        other = [m for m in odds["mods"] if m["group"] != "LocalLightningDamage"]
        self.assertAlmostEqual(light[0]["probability"] * 2, other[0]["probability"], places=9)
        self.assertAlmostEqual(odds["targetProbability"], sum(m["probability"] for m in light), places=9)
        self.assertAlmostEqual(odds["expectedGain"], sum(m["probability"] * m["gain"] for m in odds["mods"]), places=9)
        prefixes = exalt_odds(self.pob, "Weapon 1", db=FakeDB(), only_type="Prefix")
        self.assertTrue(prefixes["mods"] and all(m["type"] == "Prefix" for m in prefixes["mods"]))
        greater = exalt_odds(self.pob, "Weapon 1", db=FakeDB(), orb="Greater Exalted Orb")
        self.assertEqual(greater["eligible"], 0)
        self.assertIn("minimum modifier level 35", greater["warning"])

    def test_skill_breakdown(self):
        before = self.pob.stats(["CombinedDPS", "TotalDPS"])
        breakdown = self.pob.skill_breakdown()
        self.assertEqual(breakdown["label"], "Shred")
        skills = {s["name"]: s for s in breakdown["skills"]}
        parts = [p["label"] for p in skills["Shred"]["statSets"]]
        self.assertEqual(parts[:3], ["Normal Strikes", "Fast Strikes", "Final Strike"])
        self.assertIn("Ice Fragments", skills)
        normal = skills["Shred"]["statSets"][0]
        # The selected stat set gives the build's own numbers; the build is unchanged afterwards
        self.assertAlmostEqual(normal["TotalDPS"], before["TotalDPS"], places=3)
        physical = normal["mainHand"]["damage"]["Physical"]
        self.assertGreater(physical["max"], physical["min"])
        self.assertGreater(skills["Shred"]["statSets"][2]["mainHand"]["AverageHit"], normal["mainHand"]["AverageHit"])
        self.assertEqual(self.pob.stats(["CombinedDPS", "TotalDPS"]), before)
        other = self.pob.skill_breakdown(2)
        self.assertEqual(other["group"], 2)
        with self.assertRaises(PobEngineError):
            self.pob.skill_breakdown(99)

    def test_best_support_set(self):
        from pob2ai.advisor import best_support_set
        from pob2ai.gamedata import support_gem_tier

        before = [g["name"] for g in self.pob.summary()["socketGroups"][0]["gems"]]
        plan = best_support_set(self.pob, max_uncut_tier=2)
        self.assertTrue(plan["swaps"])
        self.assertLessEqual(len(plan["swaps"]), 2)  # Shred has two supports to replace
        for swap in plan["swaps"]:
            self.assertGreater(swap["gain"], 0)
            self.assertLessEqual(support_gem_tier(swap["gem"]), 2)
        self.assertGreater(plan["final"]["CombinedDPS"], plan["base"]["CombinedDPS"])
        # The search ran on a copy: the build is unchanged, and the changes reproduce the final result
        self.assertEqual([g["name"] for g in self.pob.summary()["socketGroups"][0]["gems"]], before)
        for change in plan["changes"]:
            self.pob.apply_change(change)
        self.assertAlmostEqual(self.pob.stats(["CombinedDPS"])["CombinedDPS"], plan["final"]["CombinedDPS"], places=6)

    def test_screenshot_needs_window(self):
        with self.assertRaises(PobEngineError):
            self.pob.call("screenshot")

    def test_compare_in_headless(self):
        # Compare entries work in headless engines too (used by tests and offline reports)
        xml = self.pob.export_xml()
        added = self.pob.compare_add(xml, "same build", fields=["CombinedDPS"])
        self.assertEqual(added["label"], "AI: same build")
        self.assertEqual(added["delta"], {})
        self.assertEqual([e["label"] for e in self.pob.compare_list()], ["AI: same build"])
        self.assertEqual(self.pob.compare_clear(), [])

    def test_roundtrip(self):
        before = self.pob.stats(["CombinedDPS", "Life", "Mana", "TotalEHP"])
        self.pob.load_build(code=self.pob.export_code())
        after = self.pob.stats(["CombinedDPS", "Life", "Mana", "TotalEHP"])
        for field, value in before.items():
            self.assertAlmostEqual(after[field], value, places=6, msg=field)


@unittest.skipUnless(HAVE_LUAJIT, "no PoB-compatible LuaJIT; run `python -m pob2ai setup`")
class CliTest(unittest.TestCase):
    def run_cli(self, *args):
        proc = subprocess.run(
            [sys.executable, "-m", "pob2ai", *args],
            cwd=AI_DIR, capture_output=True, text=True, encoding="utf-8", timeout=300,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def test_stats_and_what_if_from_files(self):
        with PobEngine() as pob:
            pob.new_build("Witch", level=60)
            pob.add_skill("Fireball 20/0  1", main=True)
            xml = pob.export_xml()
        with tempfile.TemporaryDirectory() as tmp:
            build_file = Path(tmp) / "build.xml"
            build_file.write_text(xml, encoding="utf-8")
            item_file = Path(tmp) / "ring.txt"
            item_file.write_text(RING, encoding="utf-8")

            stats = json.loads(self.run_cli("stats", str(build_file), "--fields", "Life,CombinedDPS"))
            self.assertEqual(set(stats), {"Life", "CombinedDPS"})

            result = json.loads(self.run_cli("what-if", str(build_file), "--item", str(item_file), "--fields", "Life"))
            self.assertGreater(result["variants"][0]["delta"]["Life"], 0)

            code = self.run_cli("encode", str(build_file)).strip()
            self.assertEqual(self.run_cli("decode", code), xml)


if __name__ == "__main__":
    unittest.main()
