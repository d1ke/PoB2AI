"""Market prices for PoE2 items from poe.ninja (economy endpoints only).

    market = Market()                       # current softcore league, cached for 30 minutes
    market.unique_price("Astramentis, Stellar Amulet")
    market.currency_price("Exalted Orb")
    market.to_exalted(1.5)                  # divine -> exalted at the current rate

Prices are in Divine Orbs (poe.ninja's primary currency for PoE2). Only items poe.ninja tracks are
priced: many cheap uniques and all rare items are missing (None). Requests carry only the league and
an item category; the User-Agent is generic (set POB2AI_USER_AGENT to add your own contact).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from . import paths

NINJA_API = "https://poe.ninja/poe2/api/economy"
UNIQUE_TYPES = [
    "UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueFlasks", "UniqueCharms", "UniqueJewels",
]
EXCHANGE_TYPES = [
    "Currency", "Fragments", "Abyss", "UncutGems", "LineageSupportGems", "Essences", "SoulCores", "Idols",
    "Runes", "Ritual", "Expedition", "Delirium", "Breach", "Verisium", "Forgemarks",
]
DEFAULT_USER_AGENT = "PoB2AI/0.1 (local build planner)"
# Prices backed by fewer listings than this are flagged as unreliable
MIN_LISTINGS = 10


class MarketError(RuntimeError):
    pass


@dataclass
class Price:
    name: str
    divine: float
    exalted: float
    base: str | None = None
    category: str | None = None
    listings: int | None = None
    low_confidence: bool = False
    source: str = "poe.ninja"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def __str__(self) -> str:
        amount = f"{self.divine:.2f} div" if self.divine >= 1 else f"{self.exalted:.0f} ex"
        return amount + (" (few listings)" if self.low_confidence else "")


# fetch(url, headers) -> (status, headers, body bytes); injectable for tests
Fetcher = Callable[[str, dict[str, str]], "tuple[int, dict[str, str], bytes]"]


def _urllib_fetch(url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return 304, {k.lower(): v for k, v in exc.headers.items()}, b""
        raise


def split_unique_name(name: str, base: str | None = None) -> tuple[str, str | None]:
    """PoB names uniques "Title, Base"; accept that form or the title alone."""
    if base is None and ", " in name:
        title, _, rest = name.partition(", ")
        return title.strip(), rest.strip()
    return name.strip(), base.strip() if base else None


class Market:
    def __init__(
        self,
        league: str | None = None,
        cache_dir: str | Path | None = None,
        ttl: float = 1800.0,
        fetch: Fetcher | None = None,
        user_agent: str | None = None,
    ):
        self._league = league or os.environ.get("POB2AI_LEAGUE")
        self.cache_dir = Path(cache_dir) if cache_dir else paths.repo_root() / "ai" / "local" / "cache" / "market"
        self.ttl = ttl
        self._fetch = fetch or _urllib_fetch
        self.user_agent = user_agent or os.environ.get("POB2AI_USER_AGENT") or DEFAULT_USER_AGENT
        self._uniques: dict[tuple[str, str], list[Price]] | None = None
        self._uniques_by_name: dict[str, list[Price]] | None = None
        self._exchange: dict[str, Price] | None = None
        self._rates: dict[str, float] | None = None

    # -- HTTP with a disk cache --------------------------------------------

    def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        url = f"{NINJA_API}/{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        cache_file = self.cache_dir / (hashlib.sha1(url.encode()).hexdigest() + ".json")
        cached = None
        if cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cached = None
        if cached and time.time() - cached.get("fetched", 0) < self.ttl:
            return cached["data"]
        headers = {"User-Agent": self.user_agent, "Accept": "application/json"}
        if cached and cached.get("etag"):
            headers["If-None-Match"] = cached["etag"]
        try:
            status, resp_headers, body = self._fetch(url, headers)
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            if cached:  # stale-if-error
                return cached["data"]
            raise MarketError(f"poe.ninja request failed: {exc}") from exc
        if status == 304 and cached:
            data = cached["data"]
        elif status == 200:
            data = json.loads(body.decode("utf-8"))
        elif cached:
            return cached["data"]
        else:
            raise MarketError(f"poe.ninja returned HTTP {status} for {url}")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps({
            "url": url, "fetched": time.time(), "etag": resp_headers.get("etag"), "data": data,
        }), encoding="utf-8")
        return data

    # -- league and rates ----------------------------------------------------

    @property
    def league(self) -> str:
        """The league to price in: explicit, POB2AI_LEAGUE, or poe.ninja's current softcore league."""
        if not self._league:
            leagues = self._get("leagues")
            if not leagues:
                raise MarketError("poe.ninja returned no leagues")
            self._league = leagues[0]["id"]
        return self._league

    def rates(self) -> dict[str, float]:
        """Exchange rates per Divine Orb, e.g. {"exalted": 98.3, "chaos": 21.1}."""
        if self._rates is None:
            data = self._get("exchange/current/overview", {"league": self.league, "type": "Currency"})
            self._rates = dict(data.get("core", {}).get("rates") or {})
        return self._rates

    def to_exalted(self, divine: float) -> float:
        return divine * self.rates().get("exalted", 0.0)

    def _price(self, name: str, divine: float, **kw: Any) -> Price:
        listings = kw.get("listings")
        return Price(
            name=name, divine=divine, exalted=self.to_exalted(divine),
            low_confidence=listings is not None and listings < MIN_LISTINGS, **kw,
        )

    # -- uniques ----------------------------------------------------------------

    def _load_uniques(self) -> None:
        self._uniques, self._uniques_by_name = {}, {}
        for item_type in UNIQUE_TYPES:
            data = self._get("stash/current/item/overview", {"league": self.league, "type": item_type})
            for line in data.get("lines", []):
                if line.get("corrupted") or line.get("primaryValue") is None:
                    continue
                price = self._price(
                    line["name"], float(line["primaryValue"]), base=line.get("baseType"),
                    category=line.get("category") or item_type, listings=line.get("listingCount"),
                )
                key = (line["name"].lower(), (line.get("baseType") or "").lower())
                self._uniques.setdefault(key, []).append(price)
                self._uniques_by_name.setdefault(line["name"].lower(), []).append(price)

    def unique_price(self, name: str, base: str | None = None) -> Price | None:
        """Cheapest non-corrupted listing price of a unique, matched by title and base when known."""
        if self._uniques is None:
            self._load_uniques()
        assert self._uniques is not None and self._uniques_by_name is not None
        title, base = split_unique_name(name, base)
        candidates = self._uniques.get((title.lower(), base.lower())) if base else None
        if not candidates:
            # Unknown base (or PoB names it differently): fall back to any base, but never mix in
            # Runemastered/Runeforged versions, which are a separate, pricier item
            candidates = [
                p for p in self._uniques_by_name.get(title.lower(), [])
                if not base or not (p.base or "").lower().startswith(("runemastered", "runeforged"))
            ]
        if not candidates:
            return None
        return min(candidates, key=lambda p: p.divine)

    # -- currency and other exchange items --------------------------------------

    def _load_exchange(self) -> None:
        self._exchange = {}
        for item_type in EXCHANGE_TYPES:
            try:
                data = self._get("exchange/current/overview", {"league": self.league, "type": item_type})
            except MarketError:
                continue
            names = {item["id"]: item for item in data.get("items", [])}
            for line in data.get("lines", []):
                item = names.get(line.get("id"))
                if not item or line.get("primaryValue") is None:
                    continue
                self._exchange[item["name"].lower()] = self._price(
                    item["name"], float(line["primaryValue"]), category=item.get("category") or item_type,
                )
        # The reference currency itself is not a line of its own
        self._exchange.setdefault("divine orb", self._price("Divine Orb", 1.0, category="Currency"))

    def currency_price(self, name: str) -> Price | None:
        """Price of a currency item, essence, rune, soul core, omen... by its English name."""
        if self._exchange is None:
            self._load_exchange()
        assert self._exchange is not None
        return self._exchange.get(name.strip().lower())

    def price_item(self, item: dict[str, Any]) -> Price | None:
        """Price an item summary from PobEngine (only uniques can be priced by poe.ninja)."""
        if (item.get("rarity") or "").upper() in ("UNIQUE", "RELIC"):
            return self.unique_price(item.get("name", ""))
        return None
