"""Market (poe.ninja) tests on synthetic responses: no network."""

import json
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
from pathlib import Path

from pob2ai.market import Market, MarketError, split_unique_name

LEAGUES = [{"id": "Test League", "name": "Test League"}, {"id": "HC Test League", "name": "HC Test League"}]
RATES = {"exalted": 100.0, "chaos": 20.0}


def unique_page(lines):
    return {"core": {"rates": RATES, "primary": "divine"}, "lines": lines}


UNIQUES = {
    "UniqueAccessories": unique_page([
        {"name": "Astramentis", "baseType": "Stellar Amulet", "primaryValue": 1.5, "listingCount": 70, "corrupted": False},
        {"name": "Astramentis", "baseType": "Stellar Amulet", "primaryValue": 0.9, "listingCount": 3, "corrupted": True},
        {"name": "Headhunter", "baseType": "Heavy Belt", "primaryValue": 160.0, "listingCount": 4, "corrupted": False},
    ]),
    "UniqueArmours": unique_page([
        {"name": "Edyrn's Tusks", "baseType": "Iron Cuirass", "primaryValue": 0.04, "listingCount": 3000, "corrupted": False},
        {"name": "Edyrn's Tusks", "baseType": "Runemastered Iron Cuirass", "primaryValue": 0.3, "listingCount": 27, "corrupted": False},
    ]),
}
EXCHANGE = {
    "Currency": {
        "core": {"rates": RATES, "primary": "divine"},
        "items": [{"id": "exalted", "name": "Exalted Orb", "category": "Currency"},
                  {"id": "chaos", "name": "Chaos Orb", "category": "Currency"}],
        "lines": [{"id": "exalted", "primaryValue": 0.01}, {"id": "chaos", "primaryValue": 0.05}],
    },
    "Ritual": {
        "core": {"rates": RATES},
        "items": [{"id": "omen-light", "name": "Omen of Light", "category": "Ritual"}],
        "lines": [{"id": "omen-light", "primaryValue": 3.2}],
    },
}


class FakeNinja:
    """Serves synthetic poe.ninja responses and records requests."""

    def __init__(self):
        self.requests = []
        self.fail = False
        self.etag = 'W/"v1"'

    def __call__(self, url, headers):
        self.requests.append((url, dict(headers)))
        if self.fail:
            raise urllib.error.URLError("network down")
        if headers.get("If-None-Match") == self.etag:
            return 304, {"etag": self.etag}, b""
        parsed = urllib.parse.urlparse(url)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        if parsed.path.endswith("/leagues"):
            body = LEAGUES
        elif "stash/current/item/overview" in parsed.path:
            body = UNIQUES.get(query["type"], unique_page([]))
        elif "exchange/current/overview" in parsed.path:
            body = EXCHANGE.get(query["type"], {"core": {"rates": RATES}, "items": [], "lines": []})
        else:
            return 404, {}, b""
        return 200, {"etag": self.etag}, json.dumps(body).encode()


class MarketTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ninja = FakeNinja()
        self.market = Market(cache_dir=self.tmp.name, fetch=self.ninja)

    def tearDown(self):
        self.tmp.cleanup()

    def test_league_and_rates(self):
        self.assertEqual(self.market.league, "Test League")
        self.assertEqual(self.market.rates(), RATES)
        self.assertEqual(self.market.to_exalted(1.5), 150.0)
        self.assertEqual(Market(league="Standard", cache_dir=self.tmp.name, fetch=self.ninja).league, "Standard")

    def test_unique_matching(self):
        m = self.market
        # PoB "Title, Base" form and title alone; corrupted listings are ignored
        self.assertEqual(m.unique_price("Astramentis, Stellar Amulet").divine, 1.5)
        self.assertEqual(m.unique_price("Astramentis").divine, 1.5)
        # Exact base wins; a plain base never falls back to the Runemastered version
        self.assertEqual(m.unique_price("Edyrn's Tusks, Iron Cuirass").divine, 0.04)
        self.assertEqual(m.unique_price("Edyrn's Tusks, Runemastered Iron Cuirass").divine, 0.3)
        self.assertEqual(m.unique_price("Edyrn's Tusks").divine, 0.04)
        self.assertIsNone(m.unique_price("Not A Unique"))

    def test_price_details(self):
        hh = self.market.unique_price("Headhunter")
        self.assertTrue(hh.low_confidence)
        self.assertEqual(hh.exalted, 16000.0)
        self.assertEqual(str(hh), "160.00 div (few listings)")
        self.assertEqual(str(self.market.unique_price("Edyrn's Tusks")), "4 ex")
        self.assertEqual(hh.to_dict()["base"], "Heavy Belt")

    def test_currency(self):
        self.assertEqual(self.market.currency_price("exalted orb").divine, 0.01)
        self.assertEqual(self.market.currency_price("Omen of Light").category, "Ritual")
        self.assertEqual(self.market.currency_price("Divine Orb").divine, 1.0)
        self.assertIsNone(self.market.currency_price("Mirror of Kalandra"))

    def test_price_item_only_uniques(self):
        self.assertEqual(self.market.price_item({"name": "Astramentis, Stellar Amulet", "rarity": "UNIQUE"}).divine, 1.5)
        self.assertIsNone(self.market.price_item({"name": "Doom Loop, Ruby Ring", "rarity": "RARE"}))

    def test_requests_are_anonymous(self):
        self.market.unique_price("Astramentis")
        for url, headers in self.ninja.requests:
            self.assertTrue(url.startswith("https://poe.ninja/poe2/api/economy/"))
            self.assertEqual(headers["User-Agent"], "PoB2AI/0.1 (local build planner)")
            self.assertEqual(set(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)) - {"league", "type"}, set())

    def test_cache_fresh_revalidate_and_stale(self):
        self.market.unique_price("Astramentis")
        first = len(self.ninja.requests)
        # Fresh cache: a new instance does not hit the network
        again = Market(cache_dir=self.tmp.name, fetch=self.ninja)
        self.assertEqual(again.unique_price("Astramentis").divine, 1.5)
        self.assertEqual(len(self.ninja.requests), first)
        # Expired cache: conditional request, 304 keeps the cached data
        expired = Market(cache_dir=self.tmp.name, fetch=self.ninja, ttl=0)
        self.assertEqual(expired.unique_price("Astramentis").divine, 1.5)
        self.assertTrue(all(h.get("If-None-Match") == self.ninja.etag for _, h in self.ninja.requests[first:]))
        # Network down: stale cache still answers
        self.ninja.fail = True
        offline = Market(cache_dir=self.tmp.name, fetch=self.ninja, ttl=0)
        self.assertEqual(offline.unique_price("Astramentis").divine, 1.5)

    def test_no_cache_and_no_network(self):
        self.ninja.fail = True
        with self.assertRaises(MarketError):
            self.market.unique_price("Astramentis")

    def test_split_unique_name(self):
        self.assertEqual(split_unique_name("Headhunter, Heavy Belt"), ("Headhunter", "Heavy Belt"))
        self.assertEqual(split_unique_name("Headhunter"), ("Headhunter", None))
        self.assertEqual(split_unique_name("Headhunter", "Heavy Belt"), ("Headhunter", "Heavy Belt"))


class FixedMarket:
    """Stand-in for Market with fixed unique prices (in divine)."""

    def __init__(self, prices):
        self.prices = prices

    def unique_price(self, name):
        from pob2ai.market import Price

        divine = self.prices.get(name.split(", ")[0])
        if divine is None:
            return None
        return Price(name=name, divine=divine, exalted=divine * 100)


if __name__ == "__main__":
    unittest.main()
