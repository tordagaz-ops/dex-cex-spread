"""Test helpers: a recorded set of venues, a pinned clock, a client in memory.

Everything the suite asserts is replayed from ``tests/fixtures/venues.json``, so
the tests are offline and deterministic. The recording is trimmed by
``_record.py``; the trims are documented there.

``recorded_data()``
    The recording behind an ``httpx.MockTransport``. The addresses in it are the
    six pins, so the identity check runs against real venue prices, and ``BTC``
    is the copycat case: a search for it returns pools that are not Bitcoin, and
    the server is expected to refuse rather than quote a spread.

``broken_data()``
    The same recording with chosen endpoints answering 500 or 429, so the
    degradation paths are exercised with real payloads everywhere else.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from mcp.shared.memory import create_connected_server_and_client_session

from mcp_dex_cex_spread.i18n import Locale
from mcp_dex_cex_spread.server import build_server
from mcp_dex_cex_spread.venues import DexScreener, build_venue

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "venues.json"

DEX = "https://api.dexscreener.com"

#: The three books, in the order the package scans them.
VENUES = ("bybit", "okx", "binance")

#: Tickers the recording holds for every one of the three venues.
LISTED = ("BTC", "ETH", "SOL", "PEPE", "LINK", "UNI", "JUP", "WIF", "BONK", "DOGE", "XRP")

#: In the recorded DexScreener answers and on OKX and Binance, but not in Bybit's
#: USDT spot book: the case where the DEX half exists and the CEX half does not.
BYBIT_GAP = "RAY"

#: No pool anywhere, so the query dies before any book is read.
ABSENT = "ZZZZQQ"

#: The pins whose pools the recording holds.
PINNED = {"BTC": "ethereum", "ETH": "ethereum", "SOL": "solana",
          "PEPE": "ethereum", "LINK": "ethereum", "UNI": "ethereum"}

#: An address that exists on no recorded chain.
COLD = "0x0000000000000000000000000000000000000001"


def recorded() -> dict[str, Any]:
    """The fixture file: ``{"recorded_on", "entries": {key: {...}}}``."""
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def entries() -> dict[str, dict[str, Any]]:
    return recorded()["entries"]


def key_of(url: str) -> str:
    """The fixture key for a URL: the full URL for a venue, the path for the DEX.

    DexScreener is reached through absolute URLs as well as through the client
    base, so the same endpoint would otherwise be keyed two ways.
    """
    return url[len(DEX):] if url.startswith(DEX) else url


def replay(status: dict[str, int] | None = None, missing: int = 404) -> httpx.MockTransport:
    """Serve the recording; anything unrecorded answers ``missing``.

    ``status`` overrides the reply code for chosen keys, so a test can ask what
    the tools do when one exchange is down or a pool endpoint starts refusing.
    """
    table = entries()
    overrides = status or {}

    def handler(request: httpx.Request) -> httpx.Response:
        key = key_of(str(request.url))
        entry = table.get(key)
        if entry is None:
            return httpx.Response(missing, json={"error": f"not recorded: {key}"})
        code = overrides.get(key, int(entry.get("status") or 200))
        return httpx.Response(code, json=entry.get("body"))

    return httpx.MockTransport(handler)


def recorded_data(status: dict[str, int] | None = None) -> dict[str, Any]:
    """The ``data`` argument a server is built around: transports, no clock."""
    return {"transport": replay(status)}


def all_venues_down() -> dict[str, str]:
    """Overrides that make every exchange refuse, leaving the DEX answering."""
    return {build_venue(name).url: 503 for name in VENUES}


#: The field each venue keeps its bid and ask in.
_PRICE_FIELDS = ("bid1Price", "ask1Price", "bidPx", "askPx", "bidPrice", "askPrice")


def _scaled(node: Any, factor: float) -> Any:
    if isinstance(node, dict):
        out = {}
        for name, value in node.items():
            if name in _PRICE_FIELDS and isinstance(value, (str, int, float)):
                try:
                    out[name] = f"{float(value) * factor:.10g}"
                except ValueError:
                    out[name] = value
            else:
                out[name] = _scaled(value, factor)
        return out
    if isinstance(node, list):
        return [_scaled(item, factor) for item in node]
    return node


def distorted_data(factor: float = 10.0) -> dict[str, Any]:
    """The recording with every exchange book moved by ``factor``.

    Nothing else changes, so a caller reading the answer can be certain the
    only reason for a refusal is the price gap between the pool and the book.
    """
    table = entries()

    def handler(request: httpx.Request) -> httpx.Response:
        key = key_of(str(request.url))
        entry = table.get(key)
        if entry is None:
            return httpx.Response(404, json={"error": f"not recorded: {key}"})
        body = entry.get("body")
        if key in VENUE_URLS.values():
            body = _scaled(body, factor)
        return httpx.Response(int(entry.get("status") or 200), json=body)

    return {"transport": httpx.MockTransport(handler)}


def recorded_moment() -> datetime:
    """The instant the fixture was recorded, used as the server clock."""
    stamp = recorded()["recorded_at"]
    moment = datetime.fromisoformat(stamp)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


RECORDED_NOW = recorded_moment()

#: The endpoint each exchange's book is recorded under, for error injection.
VENUE_URLS = {name: build_venue(name).url for name in VENUES}


def pinned_clock(now: datetime = RECORDED_NOW):
    return lambda: now


@asynccontextmanager
async def session(locale: str = "en", data: dict[str, Any] | None = None,
                  clock: Any = None):
    """An in-process client connected to a server built around ``data``."""
    payload = data if data is not None else recorded_data()
    server = build_server(Locale(locale), payload, clock=clock or pinned_clock(RECORDED_NOW))
    async with create_connected_server_and_client_session(server) as client:
        yield client


def payload_of(result: Any) -> dict[str, Any]:
    """The dict a FastMCP tool call answered with.

    A tool that answers non-JSON is either a schema mismatch raised by the SDK
    before the tool body ran, or a genuine defect. Both map to the same shape so
    a test can assert on them, and ``invalid_arguments`` tells them apart.
    """
    if not result.content:
        return {}
    text = result.content[0].text
    try:
        return json.loads(text)
    except ValueError:
        return {"error": "invalid_arguments", "message": text}


async def call(client: Any, name: str, **arguments: Any) -> dict[str, Any]:
    return payload_of(await client.call_tool(name, arguments))


async def tool_specs(client: Any) -> dict[str, Any]:
    listing = await client.list_tools()
    return {tool.name: tool for tool in listing.tools}


@asynccontextmanager
async def live_session(locale: str = "en"):
    """A session on the real venues, with a fresh transport per test.

    A fresh client is deliberate: an httpx pool is bound to the event loop that
    created it, so one shared across tests fails in whichever loop did not.
    """
    dex = DexScreener()
    venues = {name: build_venue(name) for name in VENUES}
    try:
        async with session(locale, {"dex": dex, "venues": venues}, clock=None) as client:
            yield client
    finally:
        await dex.aclose()
        for venue in venues.values():
            await venue.aclose()
