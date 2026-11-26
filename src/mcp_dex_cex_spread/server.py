"""The MCP surface: five read-only tools over one question.

A DEX/CEX gap is the easiest number in this portfolio to fake, so the server
answers in a fixed order and never skips a step: what asset the query means,
how firmly that is known, and only then how wide the gap is. When the identity
check fails the answer is a refusal with the evidence, not a spread.

Nothing here is imported by the data modules, so the arithmetic stays testable
without a server. Do not add ``from __future__ import annotations``: FastMCP
resolves the annotations of the tool signatures at registration time, and a
postponed-annotations module turns every argument into an opaque string.
"""

import asyncio
import math
import os
import time
from datetime import datetime, timezone
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from . import pins
from .core import UpstreamError, err
from .i18n import Locale
from .resolve import (
    REASON_NO_POOL,
    Resolution,
    resolve,
)
from .spread import (
    IDENTITY_MISMATCH,
    IDENTITY_PINNED,
    IDENTITY_PRICE,
    IDENTITY_TOLERANCE_PCT,
    VERDICT_CAPTURABLE,
    VERDICT_MARGINAL,
    VERDICT_NONE,
    best_comparison,
    compare,
    summarise,
)
from .venues import (
    CHAINS,
    DEX_NAME,
    POOLS_TTL,
    SCAN_CONCURRENCY,
    SPOT_VENUES,
    DexScreener,
    build_venue,
    spot_books,
)

SERVER_NAME = "dex-cex-spread"

DEFAULT_SIZE_USD = 10_000.0
DEFAULT_DEX_FEE_BPS = 30.0
DEFAULT_CEX_FEE_BPS = 10.0
DEFAULT_MIN_DEPTH_USD = 50_000.0
DEFAULT_LIMIT = 12
DEFAULT_POOLS = 12
DEFAULT_CANDIDATES = 6

MAX_LIMIT = 40
MAX_POOLS = 40
MAX_CANDIDATES = 20
MAX_SIZE_USD = 1e11
MAX_FEE_BPS = 1_000.0
PROBE_TIMEOUT = 10.0

IMPACT_SIZES = (1_000.0, 10_000.0, 100_000.0, 1_000_000.0)

VERDICT_KEYS = {
    VERDICT_CAPTURABLE: "msg.verdict_capturable",
    VERDICT_MARGINAL: "msg.verdict_marginal",
    VERDICT_NONE: "msg.verdict_none",
    "unverified": "msg.verdict_unverified",
}

FLAG_KEYS = {
    "thin_pool": "msg.thin_pool",
    "wide_spread": "msg.wide_spread",
    "not_stable_quoted": "msg.not_stable_quoted",
    "no_volume": "msg.no_volume",
}


class _BadInput(Exception):
    """A caller mistake, carried to the edge as our own JSON error."""

    def __init__(
        self,
        code: str,
        params: dict[str, Any] | None = None,
        payload_params: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.params = params or {}
        self.payload_params = payload_params or {}

    def payload(self, loc: Locale) -> dict[str, Any]:
        # Payload fields win over message parameters: the message wants the list
        # as a comma separated string, the payload wants it as a list.
        merged = dict(self.params)
        merged.update(self.payload_params)
        return err(self.code, loc.t(f"err.{self.code}", **self.params), **merged)


def _trim(text: Any) -> str:
    return text.strip() if isinstance(text, str) else ""


def _number_arg(raw: Any, field: str, default: float | None) -> float | None:
    """A number from a caller who may have sent a string, or nothing."""
    if raw is None:
        return default
    if isinstance(raw, bool):
        raise _BadInput("invalid_number", {"field": field, "value": raw})
    if isinstance(raw, (int, float)):
        value = float(raw)
    elif isinstance(raw, str):
        text = raw.strip().replace(",", "").replace("_", "").replace("$", "")
        if not text:
            return default
        try:
            value = float(text)
        except ValueError:
            raise _BadInput("invalid_number", {"field": field, "value": raw}) from None
    else:
        raise _BadInput("invalid_number", {"field": field, "value": raw})
    if not math.isfinite(value):
        raise _BadInput("invalid_number", {"field": field, "value": raw})
    return value


def _count_arg(raw: Any, field: str, default: int, low: int, high: int) -> int:
    value = _number_arg(raw, field, float(default))
    if value is None:
        return default
    if value != int(value) or not low <= value <= high:
        raise _BadInput("invalid_limit", {"low": low, "high": high})
    return int(value)


def _size_arg(raw: Any) -> float:
    value = _number_arg(raw, "size_usd", DEFAULT_SIZE_USD)
    if value is None or value <= 0 or value > MAX_SIZE_USD:
        raise _BadInput("invalid_size", {"value": raw if raw is not None else ""})
    return value


def _fee_arg(raw: Any, field: str, default: float) -> float:
    value = _number_arg(raw, field, default)
    if value is None or value < 0 or value > MAX_FEE_BPS:
        raise _BadInput("invalid_fee", {"field": field, "high": f"{MAX_FEE_BPS:.10g}"})
    return value


def _depth_arg(raw: Any) -> float:
    value = _number_arg(raw, "min_depth_usd", DEFAULT_MIN_DEPTH_USD)
    if value is None or value < 0:
        raise _BadInput("invalid_number", {"field": "min_depth_usd", "value": raw})
    return value


def _flag_arg(raw: Any, default: bool = True) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    if isinstance(raw, str):
        text = raw.strip().lower()
        if text in ("1", "true", "yes", "on", "y"):
            return True
        if text in ("0", "false", "no", "off", "n", ""):
            return False
    return default


def _query_arg(raw: Any) -> str:
    if raw is None:
        raise _BadInput("empty_query")
    if not isinstance(raw, str):
        raise _BadInput("bad_query")
    text = raw.strip()
    if not text:
        raise _BadInput("empty_query")
    if len(text) > 200:
        raise _BadInput("bad_query")
    return text


def _chain_arg(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise _BadInput("unknown_chain", {"chain": "", "available": ", ".join(CHAINS)})
    text = raw.strip().lower()
    if not text:
        return None
    if text not in CHAINS:
        raise _BadInput(
            "unknown_chain",
            {"chain": text, "available": ", ".join(CHAINS)},
            {"available": list(CHAINS)},
        )
    return text


def _venue_arg(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise _BadInput(
            "unknown_venue",
            {"venue": "", "available": ", ".join(SPOT_VENUES)},
            {"available": list(SPOT_VENUES)},
        )
    text = raw.strip().lower()
    if not text:
        return None
    if text not in SPOT_VENUES:
        raise _BadInput(
            "unknown_venue",
            {"venue": text, "available": ", ".join(SPOT_VENUES)},
            {"available": list(SPOT_VENUES)},
        )
    return text


def _symbols_arg(raw: Any, loc: Locale) -> tuple[list[str], list[str]]:
    """The tickers to scan, and any note the truncation earned."""
    if raw is None:
        return list(pins.DEFAULT_SCAN), []
    if isinstance(raw, str):
        items: list[Any] = raw.split(",")
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        raise _BadInput("bad_symbols")
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in items:
        if not isinstance(item, str):
            raise _BadInput("bad_symbols")
        for part in item.replace(";", ",").split(","):
            text = part.strip()
            if not text:
                continue
            upper = text.upper()
            if upper in seen:
                continue
            seen.add(upper)
            cleaned.append(upper)
    if not cleaned:
        raise _BadInput("no_symbols")
    notes: list[str] = []
    if len(cleaned) > pins.MAX_SCAN:
        notes.append(
            loc.t("msg.too_many_symbols", max=pins.MAX_SCAN, asked=len(cleaned))
        )
        cleaned = cleaned[: pins.MAX_SCAN]
    return cleaned, notes


def _pct(value: float) -> str:
    return f"{value:.10g}"


def _money(value: float | None) -> str | None:
    if value is None:
        return None
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.2f}M"
    if abs(value) >= 1_000:
        return f"{value / 1_000:.2f}k"
    return f"{value:.2f}"


def _upstream(loc: Locale, exc: UpstreamError) -> dict[str, Any]:
    key = f"err.{exc.code}"
    message = loc.t(key, detail=exc.detail or exc.code)
    if message == key:
        message = loc.t("err.upstream_unavailable", detail=exc.detail or exc.code)
    payload = err(exc.code, message, detail=exc.detail or "")
    payload["retriable"] = bool(exc.retriable)
    if exc.status is not None:
        payload["status"] = exc.status
    return payload


def _internal(loc: Locale, exc: Exception) -> dict[str, Any]:
    detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    return err("internal_error", loc.t("err.internal_error", detail=detail), detail=detail)


def _status_of(resolution: Resolution) -> str:
    if not resolution.pools:
        return "no_pool"
    if resolution.identity == IDENTITY_MISMATCH:
        return "refused"
    if resolution.identity == IDENTITY_PINNED or resolution.identity == IDENTITY_PRICE:
        return "resolved"
    return "no_reference"


def _reason_note(loc: Locale, resolution: Resolution) -> str:
    symbol = resolution.symbol or resolution.query
    if resolution.reason == REASON_NO_POOL or not resolution.pools:
        return loc.t("msg.reason_no_pool")
    if resolution.identity == IDENTITY_MISMATCH:
        return loc.t("msg.reason_mismatch", symbol=symbol)
    if resolution.identity == IDENTITY_PINNED:
        return loc.t("msg.reason_pinned", symbol=symbol)
    if resolution.identity == IDENTITY_PRICE:
        return loc.t("msg.reason_price", symbol=symbol, tolerance=_pct(IDENTITY_TOLERANCE_PCT))
    return loc.t("msg.reason_no_reference", symbol=symbol)


def _flag_note(loc: Locale, flag: str, row: Any, min_depth_usd: float) -> str:
    key = FLAG_KEYS.get(flag)
    if key is None:
        return flag
    if flag == "thin_pool":
        return loc.t(
            key,
            depth=_money(row.pool.depth_usd),
            min_depth=_money(min_depth_usd),
        )
    return loc.t(key)


def _impact_block(pool: Any) -> dict[str, Any]:
    block: dict[str, Any] = {}
    for size in IMPACT_SIZES:
        label = f"{size / 1_000:.0f}k" if size < 1_000_000 else f"{size / 1_000_000:.0f}m"
        block[label] = {
            "buy_bps": pool.impact_bps(size, buy=True),
            "sell_bps": pool.impact_bps(size, buy=False),
        }
    return block


def build_server(
    locale: Any = None,
    data: Any = None,
    clock: Any = None,
) -> FastMCP:
    """Build the server. ``data`` lets the tests inject transports and fakes."""
    loc = locale if isinstance(locale, Locale) else Locale(locale)
    if isinstance(data, dict):
        spec = data
    elif data is None:
        spec = {}
    else:
        spec = {"transport": data}

    transport = spec.get("transport")
    dex = spec.get("dex") or DexScreener(transport=transport)
    given = spec.get("venues")
    venues: dict[str, Any] = {}
    if isinstance(given, dict):
        # Ready-made adapters, so a caller that owns them can close them.
        venues.update(given)
    else:
        for name in tuple(given or SPOT_VENUES):
            try:
                venues[name] = build_venue(name, transport=transport)
            except UpstreamError:
                continue
    now = clock or (lambda: datetime.now(timezone.utc))

    def described(key: str) -> Any:
        return Field(description=loc.t(key))

    def stamp() -> str:
        moment = now()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat()

    async def books_now() -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
        failures: dict[str, str] = {}
        try:
            books = await spot_books(venues.values(), failures=failures)
        except Exception:
            return {}, {name: "unavailable" for name in venues}
        return books, failures

    def row_payload(
        row: Any,
        *,
        floor: float,
        symbol: str | None = None,
        chain: str | None = None,
        address: str | None = None,
    ) -> dict[str, Any]:
        """One comparison as a caller can read it without a second call.

        ``Comparison.as_dict`` is the comparison alone; a caller also needs to
        know which pool and which book it came from, and why the flags fired.
        """
        pool = row.pool
        book = row.quote
        item: dict[str, Any] = {
            "symbol": symbol or pool.token_symbol,
            "chain": chain or pool.chain,
            "address": address or pool.token_address,
            "dex": pool.dex,
            "pair_address": pool.pair_address,
            "price_usd": pool.price_usd,
            "depth_usd": pool.depth_usd,
            "stable_quote": pool.stable_quote,
            "bid": book.bid,
            "ask": book.ask,
            "mid": book.mid,
            "spread_bps": book.spread_bps,
            "turnover_usd_24h": book.turnover_usd,
        }
        item.update(row.as_dict())
        item["usable"] = row.usable
        item["flag_notes"] = [_flag_note(loc, flag, row, floor) for flag in row.flags]
        item["verdict_note"] = loc.t(
            VERDICT_KEYS.get(item.get("verdict"), "msg.verdict_unverified")
        )
        return item

    server = FastMCP(
        name=SERVER_NAME,
        instructions=loc.t("server.instructions"),
    )

    # -- 1. identity ------------------------------------------------------
    @server.tool(
        name="resolve_token",
        title=loc.t("tool.resolve_token.title"),
        description=loc.t("tool.resolve_token.description"),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    )
    async def resolve_token(
        query: Annotated[str, described("param.query")] = "",
        chain: Annotated[str | None, described("param.chain")] = None,
        candidates: Annotated[int | str, described("param.candidates")] = DEFAULT_CANDIDATES,
    ) -> dict[str, Any]:
        try:
            text = _query_arg(query)
            chain_arg = _chain_arg(chain)
            count = _count_arg(candidates, "candidates", DEFAULT_CANDIDATES, 1, MAX_CANDIDATES)
            books, failures = await books_now()
            resolution = await resolve(
                dex, text, chain=chain_arg, books=books, max_candidates=count
            )
            notes = [_reason_note(loc, resolution), loc.t("msg.identity_note")]
            if failures and not books:
                notes.append(loc.t("msg.no_venues"))
            payload: dict[str, Any] = {
                "status": _status_of(resolution),
                "as_of": stamp(),
                "token": resolution.as_dict(),
                "best_pool": resolution.pools[0].as_dict() if resolution.pools else None,
                "pools_found": len(resolution.pools),
                "notes": notes,
            }
            if failures:
                payload["venue_failures"] = dict(failures)
            return payload
        except _BadInput as exc:
            return exc.payload(loc)
        except UpstreamError as exc:
            return _upstream(loc, exc)
        except Exception as exc:  # noqa: BLE001 - a tool must never raise
            return _internal(loc, exc)

    # -- 2. the gap -------------------------------------------------------
    @server.tool(
        name="compare_price",
        title=loc.t("tool.compare_price.title"),
        description=loc.t("tool.compare_price.description"),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    )
    async def compare_price(
        query: Annotated[str, described("param.query")] = "",
        chain: Annotated[str | None, described("param.chain")] = None,
        size_usd: Annotated[float | str, described("param.size_usd")] = DEFAULT_SIZE_USD,
        dex_fee_bps: Annotated[float | str, described("param.dex_fee_bps")] = DEFAULT_DEX_FEE_BPS,
        cex_fee_bps: Annotated[float | str, described("param.cex_fee_bps")] = DEFAULT_CEX_FEE_BPS,
        venue: Annotated[str | None, described("param.venue")] = None,
        min_depth_usd: Annotated[
            float | str, described("param.min_depth_usd")
        ] = DEFAULT_MIN_DEPTH_USD,
    ) -> dict[str, Any]:
        try:
            text = _query_arg(query)
            chain_arg = _chain_arg(chain)
            venue_arg = _venue_arg(venue)
            size = _size_arg(size_usd)
            dex_fee = _fee_arg(dex_fee_bps, "dex_fee_bps", DEFAULT_DEX_FEE_BPS)
            cex_fee = _fee_arg(cex_fee_bps, "cex_fee_bps", DEFAULT_CEX_FEE_BPS)
            floor = _depth_arg(min_depth_usd)

            books, failures = await books_now()
            resolution = await resolve(
                dex, text, chain=chain_arg, books=books, max_candidates=DEFAULT_CANDIDATES
            )
            # Identity is decided against every book, because whether the pool is
            # the token has nothing to do with which exchange the caller will
            # hedge on; the venue filter applies to the comparison only.
            if venue_arg is not None:
                books = {k: v for k, v in books.items() if k == venue_arg}

            if not resolution.pools:
                if chain_arg:
                    return err(
                        "no_pool",
                        loc.t("err.no_pool", query=text, chain=chain_arg),
                        query=text,
                        chain=chain_arg,
                    )
                return err(
                    "no_pool", loc.t("err.no_pool_any", query=text), query=text
                )

            notes = [_reason_note(loc, resolution), loc.t("msg.identity_note")]
            payload: dict[str, Any] = {
                "status": _status_of(resolution),
                "as_of": stamp(),
                "token": resolution.as_dict(),
                "best_pool": resolution.pools[0].as_dict(),
                "size_usd": round(size, 2),
                "fees": {"dex_fee_bps": dex_fee, "cex_fee_bps": cex_fee},
                "min_depth_usd": floor,
                "comparisons": [],
                "best": None,
                "summary": None,
                "notes": notes,
            }

            if resolution.reference is None and not books:
                notes.append(loc.t("msg.no_venues"))
            if failures:
                payload["venue_failures"] = dict(failures)

            if resolution.identity == IDENTITY_MISMATCH:
                # The whole point of the server: a pool that is not the asset has
                # no spread to report. Emitting one anyway, with a flag attached,
                # is how every other tool in this market reports a fake edge.
                payload["status"] = "refused"
                payload["refused_because"] = "identity_mismatch"
                payload["candidates"] = [
                    candidate.as_dict()
                    for candidate in (resolution.candidates or [])[:DEFAULT_CANDIDATES]
                ]
                notes.append(loc.t("msg.verdict_unverified"))
                return payload

            pool = resolution.pools[0]
            reference_mid = resolution.reference.mid if resolution.reference else None
            rows = []
            unlisted: list[str] = []
            for name, book in books.items():
                ticker = (resolution.symbol or resolution.query).upper()
                quote = book.get(ticker)
                if quote is None:
                    unlisted.append(name)
                    continue
                rows.append(
                    compare(
                        pool,
                        quote,
                        size_usd=size,
                        dex_fee_bps=dex_fee,
                        cex_fee_bps=cex_fee,
                        reference_price=reference_mid,
                        pinned=resolution.pinned,
                        min_depth_usd=floor,
                    )
                )
            if unlisted:
                notes.append(
                    loc.t("msg.unlisted", symbol=(resolution.symbol or text).upper())
                )
                payload["unlisted_venues"] = unlisted
            if len(books) == 1:
                notes.append(loc.t("msg.one_venue"))

            rows.sort(key=lambda row: row.best_net_bps, reverse=True)
            rendered = [row_payload(row, floor=floor) for row in rows]
            payload["comparisons"] = rendered
            payload["summary"] = summarise(rows)

            best = best_comparison(rows)
            if best is not None:
                payload["best"] = rendered[rows.index(best)]
                notes.append(
                    loc.t(
                        "msg.fee_default",
                        dex_fee_bps=_pct(dex_fee),
                        cex_fee_bps=_pct(cex_fee),
                    )
                )
                notes.append(loc.t("msg.round_trip"))
                notes.append(loc.t("msg.impact_model"))
                if not best.breakeven_usd:
                    notes.append(loc.t("msg.breakeven_zero"))
                else:
                    notes.append(
                        loc.t("msg.breakeven", breakeven=_money(best.breakeven_usd))
                    )
            elif not rows and not unlisted and books:
                notes.append(
                    loc.t("msg.unlisted", symbol=(resolution.symbol or text).upper())
                )
            return payload
        except _BadInput as exc:
            return exc.payload(loc)
        except UpstreamError as exc:
            return _upstream(loc, exc)
        except Exception as exc:  # noqa: BLE001
            return _internal(loc, exc)

    # -- 3. the scan ------------------------------------------------------
    @server.tool(
        name="scan_spreads",
        title=loc.t("tool.scan_spreads.title"),
        description=loc.t("tool.scan_spreads.description"),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    )
    async def scan_spreads(
        symbols: Annotated[list[str] | str | None, described("param.symbols")] = None,
        chain: Annotated[str | None, described("param.chain")] = None,
        size_usd: Annotated[float | str, described("param.size_usd")] = DEFAULT_SIZE_USD,
        dex_fee_bps: Annotated[float | str, described("param.dex_fee_bps")] = DEFAULT_DEX_FEE_BPS,
        cex_fee_bps: Annotated[float | str, described("param.cex_fee_bps")] = DEFAULT_CEX_FEE_BPS,
        venue: Annotated[str | None, described("param.venue")] = None,
        min_depth_usd: Annotated[
            float | str, described("param.min_depth_usd")
        ] = DEFAULT_MIN_DEPTH_USD,
        limit: Annotated[int | str, described("param.limit")] = DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        try:
            tickers, notes = _symbols_arg(symbols, loc)
            chain_arg = _chain_arg(chain)
            venue_arg = _venue_arg(venue)
            size = _size_arg(size_usd)
            dex_fee = _fee_arg(dex_fee_bps, "dex_fee_bps", DEFAULT_DEX_FEE_BPS)
            cex_fee = _fee_arg(cex_fee_bps, "cex_fee_bps", DEFAULT_CEX_FEE_BPS)
            floor = _depth_arg(min_depth_usd)
            shown = _count_arg(limit, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)

            all_books, failures = await books_now()
            books = all_books
            if venue_arg is not None:
                books = {k: v for k, v in all_books.items() if k == venue_arg}
            if not books:
                notes.append(loc.t("msg.no_venues"))

            gate = asyncio.Semaphore(SCAN_CONCURRENCY)

            async def one(ticker: str) -> tuple[str, Resolution | None]:
                async with gate:
                    try:
                        found = await resolve(
                            dex,
                            ticker,
                            chain=chain_arg,
                            books=all_books,
                            max_candidates=1,
                        )
                        return ticker, found
                    except UpstreamError:
                        return ticker, None

            looked = await asyncio.gather(*(one(ticker) for ticker in tickers))

            rows: list[dict[str, Any]] = []
            refused: list[dict[str, Any]] = []
            missing: list[str] = []
            for ticker, resolution in looked:
                if resolution is None or not resolution.pools:
                    refused.append({"symbol": ticker, "status": "no_pool"})
                    continue
                if resolution.identity == IDENTITY_MISMATCH:
                    refused.append(
                        {
                            "symbol": ticker,
                            "status": "refused",
                            "identity": resolution.identity,
                            "reason": resolution.reason,
                            "pools_found": len(resolution.pools),
                        }
                    )
                    continue
                if resolution.identity not in (IDENTITY_PINNED, IDENTITY_PRICE):
                    refused.append(
                        {
                            "symbol": ticker,
                            "status": "no_reference",
                            "identity": resolution.identity,
                            "reason": resolution.reason,
                        }
                    )
                    continue
                pool = resolution.pools[0]
                reference_mid = resolution.reference.mid if resolution.reference else None
                ticker_quote = (resolution.symbol or ticker).upper()
                matched = 0
                for name, book in books.items():
                    quote = book.get(ticker_quote)
                    if quote is None:
                        continue
                    matched += 1
                    row = compare(
                        pool,
                        quote,
                        size_usd=size,
                        dex_fee_bps=dex_fee,
                        cex_fee_bps=cex_fee,
                        reference_price=reference_mid,
                        pinned=resolution.pinned,
                        min_depth_usd=floor,
                    )
                    rows.append(
                        row_payload(
                            row,
                            floor=floor,
                            symbol=ticker,
                            chain=resolution.chain,
                            address=resolution.address,
                        )
                    )
                if matched == 0:
                    missing.append(ticker)

            rows.sort(key=lambda item: item["best_net_bps"], reverse=True)
            kept = rows[:shown]
            compared_tickers = len({item["symbol"] for item in rows})
            payload: dict[str, Any] = {
                "status": "scanned",
                "as_of": stamp(),
                "size_usd": round(size, 2),
                "fees": {"dex_fee_bps": dex_fee, "cex_fee_bps": cex_fee},
                "min_depth_usd": floor,
                "scan": {
                    "requested": len(tickers),
                    "symbols": tickers,
                    "compared": compared_tickers,
                    "rows": len(rows),
                    "refused": refused,
                    "unlisted": missing,
                    "truncated": len(rows) > len(kept),
                },
                "rows": kept,
                "notes": notes,
            }
            payload["notes"].insert(
                0,
                loc.t(
                    "msg.scan_summary",
                    compared=compared_tickers,
                    total=len(tickers),
                    refused=len(refused),
                    unlisted=len(missing),
                ),
            )
            if not rows and not notes[1:]:
                payload["notes"].append(loc.t("msg.scan_empty"))
            if failures:
                payload["venue_failures"] = dict(failures)
            return payload
        except _BadInput as exc:
            return exc.payload(loc)
        except UpstreamError as exc:
            return _upstream(loc, exc)
        except Exception as exc:  # noqa: BLE001
            return _internal(loc, exc)

    # -- 4. the depth -----------------------------------------------------
    @server.tool(
        name="pool_liquidity",
        title=loc.t("tool.pool_liquidity.title"),
        description=loc.t("tool.pool_liquidity.description"),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    )
    async def pool_liquidity(
        query: Annotated[str, described("param.query")] = "",
        chain: Annotated[str | None, described("param.chain")] = None,
        limit: Annotated[int | str, described("param.limit")] = DEFAULT_POOLS,
    ) -> dict[str, Any]:
        try:
            text = _query_arg(query)
            chain_arg = _chain_arg(chain)
            shown = _count_arg(limit, "limit", DEFAULT_POOLS, 1, MAX_POOLS)
            books, failures = await books_now()
            resolution = await resolve(
                dex, text, chain=chain_arg, books=books, max_candidates=DEFAULT_CANDIDATES
            )
            if not resolution.pools:
                if chain_arg:
                    return err(
                        "no_pool",
                        loc.t("err.no_pool", query=text, chain=chain_arg),
                        query=text,
                        chain=chain_arg,
                    )
                return err("no_pool", loc.t("err.no_pool_any", query=text), query=text)
            rendered = []
            for pool in resolution.pools[:shown]:
                item = pool.as_dict()
                item["impact"] = _impact_block(pool)
                rendered.append(item)
            notes = [_reason_note(loc, resolution), loc.t("msg.impact_model")]
            if failures:
                notes.append(loc.t("msg.no_venues") if not books else loc.t("msg.one_venue"))
            payload: dict[str, Any] = {
                "status": _status_of(resolution),
                "as_of": stamp(),
                "token": resolution.as_dict(),
                "pools": rendered,
                "count": len(rendered),
                "pools_found": len(resolution.pools),
                "truncated": len(resolution.pools) > len(rendered),
                "impact_sizes_usd": list(IMPACT_SIZES),
                "notes": notes,
            }
            if failures:
                payload["venue_failures"] = dict(failures)
            return payload
        except _BadInput as exc:
            return exc.payload(loc)
        except UpstreamError as exc:
            return _upstream(loc, exc)
        except Exception as exc:  # noqa: BLE001
            return _internal(loc, exc)

    # -- 5. the registry --------------------------------------------------
    @server.tool(
        name="list_venues",
        title=loc.t("tool.list_venues.title"),
        description=loc.t("tool.list_venues.description"),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    )
    async def list_venues(
        probe: Annotated[bool | str, described("param.probe")] = True,
    ) -> dict[str, Any]:
        try:
            live = _flag_arg(probe, True)
            notes = [loc.t("msg.dex_aggregator")]
            if not live:
                notes.append(loc.t("msg.probe_skipped"))
            rows = []
            for name, venue in venues.items():
                entry: dict[str, Any] = {
                    "name": name,
                    "url": getattr(venue, "url", None),
                    "pair_suffix": getattr(venue, "pair_suffix", None),
                }
                if live:
                    started = time.perf_counter()
                    try:
                        book = await asyncio.wait_for(venue.snapshot(), PROBE_TIMEOUT)
                        entry["probe"] = {
                            "ok": True,
                            "symbols": len(book),
                            "latency_ms": round((time.perf_counter() - started) * 1000),
                        }
                    except asyncio.TimeoutError:
                        entry["probe"] = {
                            "ok": False,
                            "error": "timeout",
                            "message": loc.t("err.timeout"),
                        }
                    except UpstreamError as exc:
                        failed = _upstream(loc, exc)
                        entry["probe"] = {
                            "ok": False,
                            "error": exc.code,
                            "message": failed["message"],
                        }
                    except Exception as exc:  # noqa: BLE001
                        entry["probe"] = {
                            "ok": False,
                            "error": "internal_error",
                            "message": _internal(loc, exc)["message"],
                        }
                rows.append(entry)
            pins_rows = [
                {
                    "symbol": pin.symbol,
                    "token": pin.token,
                    "chain": pin.chain,
                    "address": pin.address,
                    "verified_on": pin.verified_on,
                    "evidence": pin.evidence,
                }
                for pin in pins.PINS
            ]
            dates = sorted({pin.verified_on for pin in pins.PINS})
            if dates:
                notes.append(loc.t("msg.pinned_evidence", date=dates[-1]))
            notes.append(loc.t("msg.identity_note"))
            return {
                "status": "ready",
                "as_of": stamp(),
                "dex": {
                    "name": DEX_NAME,
                    "chains": list(CHAINS),
                    "pools_ttl_s": POOLS_TTL,
                },
                "venues": rows,
                "pins": pins_rows,
                "scan": {"default": list(pins.DEFAULT_SCAN), "max": pins.MAX_SCAN},
                "notes": notes,
            }
        except _BadInput as exc:
            return exc.payload(loc)
        except UpstreamError as exc:
            return _upstream(loc, exc)
        except Exception as exc:  # noqa: BLE001
            return _internal(loc, exc)

    return server


def main() -> None:
    transport = (os.environ.get("MCP_TRANSPORT") or "stdio").strip().lower()
    server = build_server()
    if transport in ("stdio", ""):
        server.run("stdio")
    elif transport == "sse":
        server.run("sse")
    elif transport in ("http", "streamable-http", "streamable_http"):
        server.run("streamable-http")
    else:
        server.run("stdio")


if __name__ == "__main__":
    main()
