import re
import unittest
from pathlib import Path

from pob2ai.gamedata import support_gem_tier, support_gem_tiers

GEMS_LUA = Path(__file__).resolve().parents[2] / "src" / "Data" / "Gems.lua"


class SupportTierTest(unittest.TestCase):
    def test_lookup_and_renames(self):
        self.assertEqual(support_gem_tier("Brutality I"), 1)
        self.assertEqual(support_gem_tier("brutality ii"), 2)
        # In-game "Break Endurance" is PoB's "Armour Break"
        self.assertEqual(support_gem_tier("Armour Break"), 2)
        self.assertIsNone(support_gem_tier("Not A Gem"))

    def test_names_exist_in_pob(self):
        """Every recorded name (after renames) is a gem in PoB's data, so lookups can match."""
        data = support_gem_tiers()
        gems = set(re.findall(r'^\s*name = "([^"]+)",', GEMS_LUA.read_text(encoding="utf-8"), re.M))
        renames = data.get("pobNames", {})
        for tier, names in data["tiers"].items():
            for name in names:
                with self.subTest(tier=tier, name=name):
                    self.assertIn(renames.get(name, name), gems)


if __name__ == "__main__":
    unittest.main()
