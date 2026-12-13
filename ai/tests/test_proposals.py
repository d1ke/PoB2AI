import unittest

from pob2ai.proposals import format_label, format_price, label_from_stats, percent_change


class ProposalLabelTest(unittest.TestCase):
    def test_price(self):
        self.assertEqual(format_price(1.37, 98.3), "1.4 div")
        self.assertEqual(format_price(0.67, 98.3), "66 ex")
        self.assertEqual(format_price(0.001, 98.3), "1 ex")
        self.assertEqual(format_price(0.5), "0.5 div")  # no rate known
        self.assertEqual(format_price(0), "free")
        self.assertEqual(format_price(None), "?")

    def test_label(self):
        self.assertEqual(format_label("8 cheap uniques", 150.4, 100.6, "66 ex"),
                         "AI [66 ex] +150% DPS; +101% EHP; 8 cheap uniques")
        self.assertEqual(format_label("ring", 108.0, -24.2, "1 ex"), "AI [1 ex] +108% DPS; -24% EHP; ring")
        # PoB's fonts are ASCII-only
        with self.assertRaises(ValueError):
            format_label("кольцо", 1, 1, "1 ex")
        self.assertEqual(format_label("x", 0.3, -0.4, "?"), "AI [?] +0% DPS; +0% EHP; x")

    def test_label_from_stats(self):
        base = {"CombinedDPS": 100.0, "TotalEHP": 400.0}
        after = {"CombinedDPS": 250.0, "TotalEHP": 300.0}
        self.assertEqual(label_from_stats("plan", base, after, 0.7, 100.0), "AI [70 ex] +150% DPS; -25% EHP; plan")
        self.assertEqual(percent_change(0, 10), 0.0)


if __name__ == "__main__":
    unittest.main()
