"""poe2db loader tests on a synthetic page: no network."""

import json
import tempfile
import unittest
import urllib.error

from pob2ai.poe2db import Poe2DB, Poe2DBError, clean_text, join_weights, parse_page

MODS_VIEW = {
    "baseitem": {"href": "Rings"},
    "normal": [
        {"Name": "of the Brute", "Level": "1", "DropChance": "1000", "ModGenerationTypeID": "2",
         "ModFamilyList": ["Strength"],
         "str": "<span class='mod-value'>+(5<span class=\"ndash\">–</span>8)</span> to <span class=\"KeywordPopups\">Strength</span>"},
        {"Name": "Sanguine", "Level": "16", "DropChance": 500, "ModGenerationTypeID": "1",
         "ModFamilyList": ["IncreasedLife"], "str": "+(30–39) to maximum Life"},
        {"Name": "Twin", "Level": "20", "DropChance": "250", "ModGenerationTypeID": "1",
         "ModFamilyList": ["FamilyA"], "str": "first"},
        {"Name": "Twin", "Level": "20", "DropChance": "750", "ModGenerationTypeID": "1",
         "ModFamilyList": ["FamilyB"], "str": "second"},
    ],
    "essence": [{"Name": "<a class='item_currency'>Essence of the Body</a>", "Level": "6", "DropChance": 0,
                 "ModGenerationTypeID": "1", "str": "+(40-50) to maximum Life"}],
    "desecrated": [],
}
PAGE = "<html><script>var x = new ModsView(" + json.dumps(MODS_VIEW) + ");</script>" \
       "<footer>CC BY-NC-SA 3.0 unless otherwise noted.</footer></html>"


class FakeSite:
    def __init__(self):
        self.calls = 0
        self.fail = False

    def __call__(self, url, headers):
        self.calls += 1
        if self.fail:
            raise urllib.error.URLError("offline")
        assert headers["User-Agent"] == "PoB2AI/0.1 (local build planner)"
        return 200, PAGE.encode("utf-8")


class ParseTest(unittest.TestCase):
    def test_parse_page(self):
        data = parse_page(PAGE)
        brute = data["normal"][0]
        self.assertEqual(brute, {"name": "of the Brute", "level": 1, "type": "Suffix", "families": ["Strength"],
                                 "weight": 1000, "text": "+(5-8) to Strength"})
        self.assertEqual(data["normal"][1]["type"], "Prefix")
        self.assertEqual(data["normal"][1]["weight"], 500)
        self.assertEqual(data["essence"][0]["name"], "Essence of the Body")
        self.assertEqual(data["desecrated"], [])
        with self.assertRaises(Poe2DBError):
            parse_page("<html>nothing here</html>")

    def test_clean_text(self):
        self.assertEqual(clean_text("Adds <b>1</b> to <i>3</i><br>Lightning&nbsp;Damage"), "Adds 1 to 3\nLightning Damage")

    def test_page_for_base(self):
        p = Poe2DB.page_for_base
        self.assertEqual(p("Ring"), "Rings")
        self.assertEqual(p("Talisman", None, ["talisman", "weapon"]), "Talismans")
        self.assertEqual(p("Body Armour", "Armour/Energy Shield", ["str_int_armour", "armour"]), "Body_Armours_str_int")
        self.assertEqual(p("Boots", "Armour", ["str_armour"]), "Boots_str")
        self.assertEqual(p("Helmet", None, ["str_dex_int_armour"]), "Helmets_str_dex_int")
        self.assertEqual(p("Shield", "Armour", ["str_shield", "str_armour"]), "Tower_Shields")
        self.assertEqual(p("Shield", "Evasion", ["dex_shield"]), "Bucklers")
        self.assertEqual(p("Staff", "Warstaff"), "Quarterstaves")
        self.assertEqual(p("Staff"), "Staves")
        self.assertEqual(p("Flask", "Life"), "Life_Flasks")
        self.assertEqual(p("Jewel", None, ["strjewel"]), "Ruby")
        self.assertEqual(p("Jewel", None, ["strjewel", "dexjewel"]), "Diamond")
        self.assertIsNone(p("Fishing Rod"))

    def test_join_weights(self):
        db_rows = parse_page(PAGE)["normal"]
        pob_rows = [
            {"modId": "Strength1", "affix": "of the Brute", "level": 1, "type": "Suffix", "group": "Strength"},
            {"modId": "IncreasedLife3", "affix": "Sanguine", "level": 16, "type": "Prefix", "group": "IncreasedLife"},
            {"modId": "TwinB", "affix": "Twin", "level": 20, "type": "Prefix", "group": "FamilyB"},
            {"modId": "Genesis1", "affix": "Eager", "level": 24, "type": "Prefix", "group": "ArcaneSurgeEffect"},
        ]
        weights, unmatched = join_weights(pob_rows, db_rows)
        self.assertEqual(weights, {"Strength1": 1000, "IncreasedLife3": 500, "TwinB": 750})
        self.assertEqual([m["modId"] for m in unmatched], ["Genesis1"])


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.site = FakeSite()

    def tearDown(self):
        self.tmp.cleanup()

    def db(self, **kw):
        return Poe2DB(cache_dir=self.tmp.name, fetch=self.site, delay=0, **kw)

    def test_cache_and_refresh(self):
        self.assertEqual(len(self.db().page("Rings")["normal"]), 4)
        self.assertEqual(self.site.calls, 1)
        self.assertEqual(len(self.db().page("Rings")["normal"]), 4)  # fresh cache, no request
        self.assertEqual(self.site.calls, 1)
        self.assertEqual(self.db().refresh(["Rings"]), {"Rings": 4})
        self.assertEqual(self.site.calls, 2)
        cached = json.loads((self.db().cache_dir / "Rings.json").read_text(encoding="utf-8"))
        self.assertIn("CC BY-NC-SA 3.0", cached["attribution"])

    def test_stale_cache_when_offline(self):
        self.db().page("Rings")
        self.site.fail = True
        self.assertEqual(len(self.db(ttl=0).page("Rings")["normal"]), 4)
        with self.assertRaises(Poe2DBError):
            self.db().page("Amulets")


if __name__ == "__main__":
    unittest.main()
