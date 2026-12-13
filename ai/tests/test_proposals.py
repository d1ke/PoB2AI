import unittest

from pob2ai.proposals import (format_label, format_price, label_from_stats, pct_column, percent_change,
                              price_column)


class ProposalLabelTest(unittest.TestCase):
    def test_price(self):
        self.assertEqual(format_price(1.37, 98.3), "1.4 div")
        self.assertEqual(format_price(0.67, 98.3), "66 ex")
        self.assertEqual(format_price(0), "free")
        self.assertEqual(format_price(None), "?")

    def test_columns(self):
        # Two spaces per missing digit (a digit is twice as wide as a space in PoB's font)
        self.assertEqual(price_column(0.93, 98.3), "    91 ex")
        self.assertEqual(price_column(0.01, 98.3), "      1 ex")
        self.assertEqual(price_column(0, 98.3), "      0 ex")
        self.assertEqual(price_column(None, 98.3), "      ? ex")
        self.assertEqual(price_column(0.5, None), "0.5 div")
        self.assertEqual(pct_column(343.4), "  +343%")
        self.assertEqual(pct_column(77), "    +77%")
        self.assertEqual(pct_column(-24), "     -24%")  # "-" is narrower than "+": one extra space

    def test_label(self):
        self.assertEqual(format_label("8 cheap uniques", 150.4, 100.6, price_column(0.67, 98.3)),
                         "AI [    66 ex]   +150% DPS;   +101% EHP; 8 cheap uniques")
        with self.assertRaises(ValueError):  # PoB's fonts are ASCII-only
            format_label("кольцо", 1, 1, "1 ex")

    def test_label_from_stats(self):
        base = {"CombinedDPS": 100.0, "TotalEHP": 400.0}
        after = {"CombinedDPS": 250.0, "TotalEHP": 300.0}
        self.assertEqual(label_from_stats("plan", base, after, 0.7, 100.0),
                         "AI [    70 ex]   +150% DPS;      -25% EHP; plan")
        self.assertEqual(percent_change(0, 10), 0.0)


if __name__ == "__main__":
    unittest.main()
