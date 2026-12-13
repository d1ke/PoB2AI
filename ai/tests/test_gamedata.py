import re
import unittest
from pathlib import Path

from pob2ai.gamedata import max_uncut_tier_for_level, support_gem_tier, support_gem_tiers

GEMS_LUA = Path(__file__).resolve().parents[2] / "src" / "Data" / "Gems.lua"


class SupportTierTest(unittest.TestCase):
    def test_lookup_and_renames(self):
        self.assertEqual(support_gem_tier("Brutality I"), 1)
        self.assertEqual(support_gem_tier("brutality ii"), 2)
        # In-game "Break Endurance" is PoB's "Armour Break"
        self.assertEqual(support_gem_tier("Armour Break"), 2)
        self.assertIsNone(support_gem_tier("Not A Gem"))
        self.assertEqual(support_gem_tier("Life Leech I"), 2)
        self.assertEqual(support_gem_tier("Life Leech III"), 5)
        self.assertIsNone(support_gem_tier("Bleed III"))  # not in the cutting window

    def test_tier_by_character_level(self):
        # Uncut support gems of level 2/3/4/5 drop from area level 16/33/45/55
        for level, tier in [(1, 1), (15, 1), (16, 2), (26, 2), (29, 2), (32, 2), (33, 3), (44, 3), (45, 4), (55, 5), (90, 5)]:
            with self.subTest(level=level):
                self.assertEqual(max_uncut_tier_for_level(level), tier)

    def test_granted_skill_sockets(self):
        from pob2ai.gamedata import granted_skill_sockets, min_item_level_for_sockets

        # Shred on an item level 26 talisman is skill level 8: two sockets until a level 10 skill
        self.assertEqual([granted_skill_sockets(lv) for lv in (1, 8, 9, 10, 14, 15, 19, 20)], [2, 2, 2, 3, 3, 4, 4, 5])
        self.assertEqual([min_item_level_for_sockets(n) for n in (2, 3, 4, 5)], [1, 36, 62, 80])

    def test_names_exist_in_pob(self):
        """Every recorded name (after renames) is a gem in PoB's data, so lookups can match."""
        data = support_gem_tiers()
        gems = set(re.findall(r'^\s*name = "([^"]+)",', GEMS_LUA.read_text(encoding="utf-8"), re.M))
        renames = data.get("pobNames", {})
        not_in_pob = set(data.get("notInPob", []))
        for tier, names in data["tiers"].items():
            for name in names:
                if name in not_in_pob:
                    continue
                with self.subTest(tier=tier, name=name):
                    self.assertIn(renames.get(name, name), gems)


if __name__ == "__main__":
    unittest.main()
