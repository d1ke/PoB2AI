"""Mod support report: triage and summaries (unit), engine method and CLI (integration)."""

import io
import json
import unittest
from contextlib import redirect_stdout

from pob2ai import PobEngine
from pob2ai.cli import build_parser, main
from pob2ai.mod_support import report_output, select_lines, summarize, triage
from pob2ai.paths import PobPathError, find_luajit

try:
    find_luajit()
    HAVE_LUAJIT = True
except PobPathError:
    HAVE_LUAJIT = False


def _report():
    return {
        "source": "cache",
        "categories": {
            "unique": {"lines": 10, "ok": 6, "ignored": 1, "partial": 1, "unsupported": 2},
            "affix:Item": {"lines": 4, "ok": 3, "ignored": 0, "partial": 0, "unsupported": 1},
        },
        "uniques": {"total": 4, "withIssues": 1},
        "lines": [
            {"category": "unique", "status": "unsupported", "template": "#% increased Glory generation",
             "example": "20% increased Glory generation", "count": 2, "owners": ["A", "B", "C"]},
            {"category": "unique", "status": "partial", "template": "Some brand new wording",
             "example": "Some brand new wording", "count": 1, "owners": ["D"]},
            {"category": "affix:Item", "status": "unsupported", "template": "#% increased Quantity of Gold Dropped by Slain Enemies",
             "example": "10% increased Quantity of Gold Dropped by Slain Enemies", "count": 1, "owners": ["GoldFound1"]},
        ],
    }


class TriageTest(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(triage("#% increased Quantity of Gold Dropped by Slain Enemies")[0], "no-effect")
        self.assertEqual(triage("Remnants can be collected from #% further away")[0], "no-effect")
        self.assertEqual(triage("#% increased Glory generation")[0], "mechanic")
        self.assertEqual(triage("Skills have #% chance to not remove Elemental Infusions but still count as consuming them")[0],
                         "mechanic")
        self.assertEqual(triage("#% of Physical Damage prevented Recouped as Energy Shield per monster Power")[0], "mechanic")
        self.assertEqual(triage("UniqueColdDamageOnWeapon#")[0], "data")
        self.assertEqual(triage("Some brand new wording"), (None, None))

    def test_named_mechanics_after_on_event_rules(self):
        # "consum" names a mechanic, but recovery on consuming a charge is still an on-event gain
        self.assertEqual(triage("Recover #% of maximum Life for each Endurance Charge consumed")[0], "no-effect")
        self.assertEqual(triage("Freeze you inflict can be Consumed +# times before being removed")[0], "mechanic")

    def test_generic_no_effect_rules_skip_damage_lines(self):
        # "blind" alone is utility, but a damage line that counts blinded enemies needs a calculation
        self.assertEqual(triage("#% chance to Blind Enemies on Hit")[0], "no-effect")
        self.assertEqual(triage("#% increased Physical Damage per Blinded Enemy in your Presence")[0], "mechanic")


class SummaryTest(unittest.TestCase):
    def test_summarize(self):
        summary = summarize(_report())
        self.assertEqual(list(summary), ["affix:Item", "unique"])  # PoB category order
        self.assertEqual(summary["unique"]["notSupported"], 3)
        self.assertEqual(summary["unique"]["notSupportedPct"], 30.0)
        self.assertEqual(summary["unique"]["triage"], {"mechanic": 2, "untriaged": 1})
        self.assertEqual(summary["affix:Item"]["triage"], {"no-effect": 1})

    def test_output_filters(self):
        out = report_output(_report(), statuses=["unsupported"], owners=1)
        self.assertEqual(out["uniques"]["withIssuesPct"], 25.0)
        self.assertEqual([g["category"] for g in out["lines"]], ["affix:Item", "unique"])
        self.assertEqual(out["lines"][1]["owners"], ["A"])
        self.assertEqual(out["lines"][1]["triage"], "mechanic")
        untriaged = select_lines(_annotated(), kinds=["untriaged"])
        self.assertEqual([g["template"] for g in untriaged], ["Some brand new wording"])
        self.assertNotIn("lines", report_output(_report(), summary_only=True))

    def test_cli_arguments(self):
        args = build_parser().parse_args(["mod-support", "--category", "affix,unique", "--status", "partial",
                                          "--triage", "untriaged", "--fresh", "--limit", "3"])
        self.assertEqual(args.category, ["affix,unique"])
        self.assertEqual(args.status, ["partial"])
        self.assertTrue(args.fresh)


def _annotated():
    from pob2ai.mod_support import annotate
    return annotate(_report())


@unittest.skipUnless(HAVE_LUAJIT, "no PoB-compatible LuaJIT; run `python -m pob2ai setup`")
class ModSupportEngineTest(unittest.TestCase):
    pob: PobEngine

    @classmethod
    def setUpClass(cls):
        cls.pob = PobEngine().start()

    @classmethod
    def tearDownClass(cls):
        cls.pob.close()

    def test_runes_report(self):
        report = self.pob.mod_support(["affix:Runes"])
        self.assertEqual(report["source"], "cache")
        self.assertEqual(list(report["categories"]), ["affix:Runes"])
        counts = report["categories"]["affix:Runes"]
        self.assertEqual(counts["lines"], counts["ok"] + counts["ignored"] + counts["partial"] + counts["unsupported"])
        self.assertNotIn("uniques", report)
        templates = {g["template"]: g for g in report["lines"]}
        # Parsed since the first coverage batch (Stone Runes)
        self.assertNotIn("+# to Stun and Ailment Threshold", templates)
        corrupt = templates["Corrupting will always result in change"]
        self.assertEqual(corrupt["status"], "unsupported")
        self.assertTrue(any(owner.startswith("Atziri's Soul Core") for owner in corrupt["owners"]))

    def test_prefix_and_tree_owners(self):
        report = self.pob.mod_support(["tree"], max_owners=2)
        self.assertTrue(all(name.startswith("tree:") for name in report["categories"]))
        self.assertIn("tree:Keystone", report["categories"])
        keystone = [g for g in report["lines"] if g["category"] == "tree:Keystone"]
        self.assertTrue(keystone)
        self.assertTrue(all(len(g["owners"]) <= 2 for g in report["lines"]))
        self.assertRegex(keystone[0]["owners"][0], r" #\d+$")  # node name and id

    def test_fresh_parse_matches_mod_cache(self):
        # Data/ModCache.lua must match ModParser.lua (CI checks the same after regenerating it)
        for category in ("affix:Corruption", "tree:Keystone", "affix:Jewel"):
            cached = self.pob.mod_support([category])
            fresh = self.pob.mod_support([category], fresh=True)
            self.assertEqual(fresh["source"], "parser")
            self.assertEqual(cached["categories"], fresh["categories"], category)

    def test_items_with_newly_parsed_lines_change_stats(self):
        # Lines from the first parser batch, checked end to end on an equipped item
        self.pob.new_build("Witch", level=60)
        self.pob.add_skill("Fireball 20/0  1", main=True)
        amulet = "Rarity: Rare\nTest Pendant\nGold Amulet\n+40 to Stun and Ailment Threshold\n" \
                 "+150% Surpassing chance to Pierce a target\n50% increased Mana Cost Efficiency of Spells"
        fields = ["StunThreshold", "AilmentThreshold", "PierceCount", "ManaCost"]
        variant = self.pob.what_if([{"item": {"raw": amulet, "slot": "Amulet"}}], fields)["variants"][0]
        self.assertNotIn("error", variant)
        self.assertAlmostEqual(variant["delta"]["StunThreshold"], 40)
        self.assertAlmostEqual(variant["delta"]["AilmentThreshold"], 40)
        self.assertAlmostEqual(variant["delta"]["PierceCount"], 1.5)
        self.assertLess(variant["delta"]["ManaCost"], 0)

    def test_hand_wrap_defences_scale_with_level(self):
        # Second parser batch: "Has +N to <defence> per 2 player levels" (hand wraps) is a local per-level defence
        self.pob.new_build("Witch", level=50)
        plain = "Rarity: Rare\nTest Wraps\nGauze Wraps\nQuality: 0"
        wraps = plain + "\nHas +2 to Evasion Rating per 2 player levels\nHas +1 to maximum Energy Shield per 2 player levels"
        fields = ["Evasion", "EnergyShield"]
        result = self.pob.what_if([{"item": {"raw": plain, "slot": "Gloves"}},
                                   {"item": {"raw": wraps, "slot": "Gloves"}}], fields)["variants"]
        self.assertNotIn("error", result[0])
        self.assertNotIn("error", result[1])
        self.assertAlmostEqual(result[1]["delta"]["Evasion"] - result[0]["delta"]["Evasion"], 50)
        self.assertAlmostEqual(result[1]["delta"]["EnergyShield"] - result[0]["delta"]["EnergyShield"], 25)

    def test_cli(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["mod-support", "--category", "affix:Corruption", "--limit", "1", "--owners", "1"])
        self.assertEqual(code, 0)
        result = json.loads(out.getvalue())
        self.assertEqual(list(result["summary"]), ["affix:Corruption"])
        self.assertLessEqual(len(result["lines"]), 1)
        self.assertIn(result["lines"][0]["triage"], ("parser", "mechanic", "no-effect", "data", None))


if __name__ == "__main__":
    unittest.main()
