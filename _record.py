"""Record the venue answers the test suite replays.

Run this when a venue changes the shape of its payload, and commit the fixture
that falls out of it. Nothing in the test suite touches the network, so every
shape assertion in ``tests/`` is really an assertion about the recording.

The recording is trimmed, and the trim is deliberate rather than cosmetic:

* a spot book is kept only for the tickers the tests measure, because Binance
  returns three thousand rows and the test suite needs twelve of them;
* a search result keeps the deepest pool of every distinct contract, because a
  search is a candidate list and one pool per contract is enough to prove which
  contract the ticker means;
* a token-pairs answer keeps the eight deepest pools, because the point of that
  endpoint is the choice between pools.

Every trim keeps the deepest pools, so the pool a test sees is the pool the
venue would have nominated too.

    python _record.py

Writes ``tests/fixtures/venues.json``.
"""

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from mcp_dex_cex_spread import pins  # noqa: E402
from mcp_dex_cex_spread.venues import SPOT_VENUES, build_venue  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "venues.json"

DEX = "https://api.dexscreener.com"

#: The default watchlist plus one ticker per interesting failure: ``ZZZZQQ`` has no
#: pool anywhere, and ``BTC`` is the copycat case where no pool agrees with the
#: exchange price closely enough to be believed.
SEARCHES = tuple(pins.DEFAULT_SCAN) + ("ZZZZQQ",)

#: One address that exists nowhere, to prove a 404 is a pool answer and not a crash.
COLD_ADDRESS = ("ethereum", "0x0000000000000000000000000000000000000001")

#: Spot tickers the tests measure. Everything else is dropped.
KEEP_SYMBOLS = frozenset(
    {"BTC", "ETH", "SOL", "PEPE", "LINK", "UNI", "JUP", "WIF", "BONK", "RAY", "DOGE", "XRP"}
)

KEEP_SEARCH_POOLS = 1
KEEP_TOKEN_POOLS = 8


def _side(raw: dict) -> float:
    """The smaller side of the pool, the same honest measure the package uses."""
    liquidity = raw.get("liquidity") or {}
    price = raw.get("priceUsd")
    native = raw.get("priceNative")
    try:
        price = float(price)
    except (TypeError, ValueError):
        return 0.0
    base = float(liquidity.get("base") or 0.0) * price
    quote = 0.0
    try:
        quote = float(liquidity.get("quote") or 0.0) * price / float(native)
    except (TypeError, ValueError, ZeroDivisionError):
        quote = 0.0
    return min(base, quote)


def _trim_pairs(pairs: list, per_contract: int) -> list:
    """Keep the deepest pools, and never lose a contract on the way."""
    grouped: dict[tuple, list] = {}
    order: list[tuple] = []
    for raw in pairs:
        base = raw.get("baseToken") or {}
        key = (raw.get("chainId"), base.get("address"))
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(raw)
    kept: list = []
    for key in order:
        pools = grouped[key]
        if len(pools) > per_contract:
            pools = sorted(pools, key=_side, reverse=True)[:per_contract]
        kept.extend(pools)
    return kept


def _base_of(venue, row: dict) -> str | None:
    pair = str(row.get("symbol") or row.get("instId") or "")
    suffix = f"{venue.separator}{venue.pair_suffix}"
    if not pair.upper().endswith(suffix.upper()):
        return None
    return pair[: len(pair) - len(suffix)] or None


def _trim_book(venue, body):
    rows = list(venue.rows(body))
    kept = [row for row in rows if (_base_of(venue, row) or "").upper() in KEEP_SYMBOLS]
    if isinstance(body, list):
        return kept
    trimmed = dict(body)
    if isinstance(trimmed.get("result"), dict):
        trimmed["result"] = {**trimmed["result"], "list": kept}
    elif isinstance(trimmed.get("data"), list):
        trimmed["data"] = kept
    return trimmed


async def main() -> int:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    table: dict[str, dict] = {}
    async with httpx.AsyncClient(timeout=30.0) as client:

        async def grab(url: str, trim=None) -> None:
            key = url[len(DEX):] if url.startswith(DEX) else url
            try:
                answer = await client.get(url)
            except Exception as exc:  # noqa: BLE001 - a dead venue is data too
                print(f"FAIL {key}: {type(exc).__name__}: {exc}")
                return
            try:
                body = answer.json()
            except ValueError:
                print(f"FAIL {key}: not json")
                return
            if trim is not None:
                body = trim(body)
            table[key] = {"status": answer.status_code, "url": url, "body": body}
            size = len(json.dumps(body))
            print(f"ok   {key} {answer.status_code} {size} bytes")

        for name in SPOT_VENUES:
            venue = build_venue(name)
            await grab(venue.url, lambda body, v=venue: _trim_book(v, body))

        for ticker in SEARCHES:
            await grab(
                f"{DEX}/latest/dex/search?q={ticker}",
                lambda body, n=KEEP_SEARCH_POOLS: {
                    **body,
                    "pairs": _trim_pairs(list((body or {}).get("pairs") or []), n),
                },
            )

        targets = [(pin.chain, pin.address) for pin in pins.PINS] + [COLD_ADDRESS]
        for chain, address in targets:
            await grab(
                f"{DEX}/token-pairs/v1/{chain}/{address}",
                lambda body: _trim_pairs(list(body or []), KEEP_TOKEN_POOLS),
            )

    payload = {
        "recorded_on": now.date().isoformat(),
        "recorded_at": now.isoformat(),
        "note": (
            "Trimmed recording: deepest pool per contract in search answers, eight "
            "deepest pools per token, and only the tickers the tests measure from "
            "each spot book."
        ),
        "entries": dict(sorted(table.items())),
    }
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(payload, indent=1, sort_keys=False), encoding="utf-8")
    print(f"\nwrote {FIXTURE} ({FIXTURE.stat().st_size} bytes, {len(table)} entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
