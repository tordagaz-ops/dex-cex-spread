"""Venue adapters: one DEX aggregator, three centralised spot books.

The DEX side is DexScreener, which is not a venue but an index over the venues;
that is why it is modelled as a single adapter with a ``chain`` argument rather
than one adapter per exchange. The centralised side is three spot books, each a
subclass with a different envelope and a different symbol spelling.

Everything is cached in-process: DexScreener allows 300 requests a minute, and the
three spot snapshots are between 150 KB and 400 KB each, so a scan that asks the
same question twice must not ask the network twice.
"""

from __future__ import annotations

import asyncio
from typing import Any, Iterable
from urllib.parse import quote as url_quote

from .core import HttpClient, TTLCache, UpstreamError
from .spread import Quote, build_quote, number

DEX_NAME = "dexscreener"
SPOT_VENUES = ("bybit", "okx", "binance")
CHAINS = (
    "ethereum", "solana", "base", "bsc", "arbitrum", "polygon", "avalanche",
    "optimism", "ton", "tron", "sui", "hyperevm",
)

SPOT_TTL = 5.0
POOLS_TTL = 10.0
SEARCH_TTL = 15.0

# DexScreener's documented ceiling is 300 requests a minute; six at a time keeps a
# twenty-symbol scan well inside it and finishes in about a second.
SCAN_CONCURRENCY = 6


class DexScreener:
    """The DEX side: token pools by chain and address, and the ticker search."""

    def __init__(self, transport: Any = None) -> None:
        self.http = HttpClient("https://api.dexscreener.com", transport=transport)
        self._cache = TTLCache(max_entries=512)

    async def aclose(self) -> None:
        await self.http.aclose()

    async def _list(self, path: str, ttl: float) -> list[dict]:
        body = await self._cache.get_or_set(
            path, ttl, lambda: self.http.get_json(path)
        )
        if isinstance(body, list):
            return body
        if isinstance(body, dict):
            pairs = body.get("pairs")
            if isinstance(pairs, list):
                return pairs
        raise UpstreamError("bad_payload", f"expected a list of pairs from {path}")

    async def search(self, query: str) -> list[dict]:
        """Every pair that mentions ``query``.

        This endpoint is a relevance search, not a ranking: on 2026-11-26 the
        answer for "BTC" was thirty copycat pools and no WBTC. It is used only as
        a candidate source, never as the answer.
        """
        # The search path is /latest/dex/search and the token path is not, so the
        # full URL is passed rather than a relative one.
        return await self._list(f"/latest/dex/search?q={url_quote(query, safe='')}", SEARCH_TTL)

    async def token_pairs(self, chain: str, address: str) -> list[dict]:
        """All pools of one contract on one chain, up to the venue's cap of 30.

        A 404 here means the chain has never heard of the address, which is an
        answer rather than a failure: probing Ethereum, then Base, then Arbitrum
        for one unknown address must not end in an exception on the second hop.
        """
        try:
            return await self._list(
                f"https://api.dexscreener.com/token-pairs/v1/{chain}/{address}", POOLS_TTL
            )
        except UpstreamError as exc:
            if exc.status == 404:
                return []
            raise

    async def pair(self, chain: str, pair_address: str) -> dict | None:
        body = await self._cache.get_or_set(
            f"pair:{chain}:{pair_address}", POOLS_TTL,
            lambda: self.http.get_json(f"/latest/dex/pairs/{chain}/{pair_address}"),
        )
        if not isinstance(body, dict):
            return None
        pair = body.get("pair")
        if isinstance(pair, dict):
            return pair
        pairs = body.get("pairs")
        if isinstance(pairs, list) and pairs:
            return pairs[0]
        return None


class SpotVenue:
    """One centralised spot book, reduced to a symbol -> best bid and ask map."""

    name = ""
    url = ""
    pair_suffix = "USDT"
    separator = ""

    def __init__(self, transport: Any = None) -> None:
        self.http = HttpClient(transport=transport)
        self._cache = TTLCache(max_entries=8)

    async def aclose(self) -> None:
        await self.http.aclose()

    def rows(self, body: Any) -> Iterable[dict]:
        raise NotImplementedError

    def price_fields(self, row: dict) -> tuple[float, float, float | None]:
        raise NotImplementedError

    def pair_id(self, symbol: str) -> str:
        return f"{symbol.upper()}{self.separator}{self.pair_suffix}"

    #: ``3L`` and ``3S`` mark a leveraged token on their own: no listed ticker
    #: ends with them by accident.
    LEVERAGE_DOUBLES = ("3L", "3S")

    #: Word marks are only believed when the underlying is listed in the same
    #: book. Testing substrings instead dropped JUP, whose name contains UP, and
    #: reported Jupiter as unlisted on every exchange.
    LEVERAGE_MARKS = ("UP", "DOWN", "BULL", "BEAR")

    @classmethod
    def _is_leverage(cls, base: str, known: set[str]) -> bool:
        upper = base.upper()
        if upper.endswith(cls.LEVERAGE_DOUBLES):
            return True
        for mark in cls.LEVERAGE_MARKS:
            if upper.endswith(mark) and len(upper) > len(mark):
                if upper[: -len(mark)] in known:
                    return True
        return False

    def parse(self, body: Any) -> dict[str, Quote]:
        suffix = f"{self.separator}{self.pair_suffix}"
        found: dict[str, tuple[str, str, dict]] = {}
        for row in self.rows(body):
            pair = str(row.get("symbol") or row.get("instId") or "")
            if not pair.upper().endswith(suffix.upper()):
                continue
            base = pair[: len(pair) - len(suffix)]
            if base:
                found.setdefault(base.upper(), (pair, base, row))
        known = set(found)
        books: dict[str, Quote] = {}
        for upper, (pair, base, row) in found.items():
            if self._is_leverage(base, known):
                continue
            bid, ask, turnover = self.price_fields(row)
            quote = build_quote(self.name, pair, bid, ask, turnover)
            if quote is not None:
                books[upper] = quote
        return books

    async def snapshot(self) -> dict[str, Quote]:
        """The whole book as a symbol map, cached for a few seconds."""
        body = await self._cache.get_or_set(self.url, SPOT_TTL,
                                           lambda: self.http.get_json(self.url))
        return self.parse(body)


class Bybit(SpotVenue):
    name = "bybit"
    url = "https://api.bybit.com/v5/market/tickers?category=spot"

    def rows(self, body: Any) -> Iterable[dict]:
        return ((body or {}).get("result") or {}).get("list") or []

    def price_fields(self, row: dict) -> tuple[float, float, float | None]:
        return (number(row.get("bid1Price")), number(row.get("ask1Price")),
                number(row.get("turnover24h")) or None)


class Okx(SpotVenue):
    name = "okx"
    url = "https://www.okx.com/api/v5/market/tickers?instType=SPOT"
    separator = "-"

    def rows(self, body: Any) -> Iterable[dict]:
        return (body or {}).get("data") or []

    def price_fields(self, row: dict) -> tuple[float, float, float | None]:
        return (number(row.get("bidPx")), number(row.get("askPx")),
                number(row.get("volCcy24h")) or None)


class Binance(SpotVenue):
    name = "binance"
    url = "https://api.binance.com/api/v3/ticker/bookTicker"

    def rows(self, body: Any) -> Iterable[dict]:
        return body if isinstance(body, list) else []

    def price_fields(self, row: dict) -> tuple[float, float, float | None]:
        # bookTicker carries no turnover; the field stays None rather than being
        # filled with a number from another endpoint that would not be comparable.
        return number(row.get("bidPrice")), number(row.get("askPrice")), None


def build_venue(name: str, transport: Any = None) -> SpotVenue:
    venues = {"bybit": Bybit, "okx": Okx, "binance": Binance}
    if name not in venues:
        raise UpstreamError("unknown_venue", f"no adapter for {name!r}")
    return venues[name](transport=transport)


async def spot_books(venues: Iterable[SpotVenue], *,
                     failures: dict[str, str] | None = None) -> dict[str, dict[str, Quote]]:
    """Every venue's book at once, keyed by venue name.

    A venue that fails does not take the others with it: it contributes an empty
    book under its name, so the caller can name the book that is missing instead
    of silently comparing against fewer venues than promised. When ``failures`` is
    given, the error code of each failure is written into it, so the answer can
    say *why* a venue is missing rather than only that it is.
    """
    venue_list = list(venues)
    names = [venue.name for venue in venue_list]
    results = await asyncio.gather(*[venue.snapshot() for venue in venue_list],
                                   return_exceptions=True)
    books: dict[str, dict[str, Quote]] = {}
    for name, result in zip(names, results):
        if isinstance(result, Exception):
            books[name] = {}
            if failures is not None:
                failures[name] = str(getattr(result, "code", type(result).__name__))
        else:
            books[name] = result
    return books
