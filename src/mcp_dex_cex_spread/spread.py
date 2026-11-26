"""The arithmetic of a DEX/CEX spread, with no HTTP, no clock and no locale.

Everything here takes numbers and returns numbers, so it can be tested against
pools and books worked out by hand. The two decisions worth reading twice:

**Depth is the smaller side of the pool, not the reported liquidity.** DexScreener
reports ``liquidity.usd`` as the sum of both sides priced in USD, and the USD
price of a pool's base side is the token's own price -- which a scam token sets
itself. A pool can therefore claim a billion dollars of liquidity while holding
$9 of real money on the quote side. ``depth_usd = min(base_side, quote_side)`` is
the number that cannot be inflated that way.

**Price impact is the constant-product average fill, not the marginal price.** A
swap of S dollars against a quote reserve y fills at an average of ``S/y`` above
the mid, which is the number a trader actually pays. Concentrated-liquidity pools
usually do better than this, so the estimate is an upper bound -- the safe
direction for "is this spread real".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

# Quote tokens that are themselves worth about a dollar. A pool quoted in one of
# these can be compared with a USD spot price without a second conversion.
STABLES = frozenset({
    "USDC", "USDT", "DAI", "BUSD", "TUSD", "FDUSD", "USDE", "USDS", "PYUSD",
    "USDD", "USD1", "USDG", "USD+", "CRVUSD", "GHO", "LUSD", "FRAX", "USDP",
})

# A DEX price this far from the liquid CEX price is not the same asset. Measured
# on 2026-11-26: the pools that answer a search for "BTC" quote $0.0000024 while
# the CEX says $60,933, a gap of 99.999996 %.
IDENTITY_TOLERANCE_PCT = 25.0

# Beyond this a spread is not an opportunity, it is a different token or a pool
# nobody trades. 25 % is generous; real cross-venue gaps on a verified asset are
# basis points.
WIDE_SPREAD_BPS = 2_500.0

# Below this the spread does not pay the two taker fees even before impact.
MARGINAL_BPS = 50.0

DEFAULT_DEX_FEE_BPS = 30.0
DEFAULT_CEX_FEE_BPS = 10.0

DIRECTIONS = ("dex_to_cex", "cex_to_dex")


class SpreadError(Exception):
    """A failure that belongs to the caller, not to the venue."""

    def __init__(self, code: str, **context: object) -> None:
        super().__init__(code)
        self.code = code
        self.context = context


def number(value: object, default: float = 0.0) -> float:
    """DexScreener sends numbers as strings, and sometimes as nothing at all."""
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def round_price(value: float | None) -> float | None:
    """Ten significant digits: a memecoin at 2.4e-06 must not collapse to 0.0."""
    if value is None:
        return None
    return float(f"{value:.10g}")


def round_bps(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


def safe_pct(numerator: float, denominator: float) -> float | None:
    if not denominator:
        return None
    return round(100.0 * (numerator / denominator - 1.0), 4)


# --------------------------------------------------------------------------- #
# Pools
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Pool:
    """One liquidity pool, normalised so the queried token is always the base."""

    chain: str
    dex: str
    pair_address: str
    token_symbol: str
    token_address: str
    other_symbol: str
    other_address: str
    price_usd: float
    base_side_usd: float
    quote_side_usd: float
    volume_24h_usd: float
    price_change_24h_pct: float | None
    created_at: datetime | None
    labels: tuple[str, ...]
    url: str

    @property
    def depth_usd(self) -> float:
        """Real money either side of the pool: the side that cannot be inflated."""
        return min(self.base_side_usd, self.quote_side_usd)

    @property
    def liquidity_usd(self) -> float:
        return self.base_side_usd + self.quote_side_usd

    @property
    def stable_quote(self) -> bool:
        return self.other_symbol.upper() in STABLES

    @property
    def turn_ratio(self) -> float | None:
        """24 h volume over real depth. A pool claiming depth it never trades is a lie."""
        if not self.depth_usd:
            return None
        return round(self.volume_24h_usd / self.depth_usd, 4)

    def impact_bps(self, size_usd: float, *, buy: bool) -> float | None:
        """Average fill impact for a swap of ``size_usd``.

        Buying the token spends quote, so the reserve that matters is the quote
        side; selling the token adds to it, so the base side matters. Both are
        linear in size, which is the small-trade limit of the constant-product
        average fill.
        """
        reserve = self.quote_side_usd if buy else self.base_side_usd
        if reserve <= 0:
            return None
        return round(10_000.0 * size_usd / reserve, 2)

    def as_dict(self) -> dict[str, object]:
        return {
            "chain": self.chain,
            "dex": self.dex,
            "pair_address": self.pair_address,
            "token_symbol": self.token_symbol,
            "token_address": self.token_address,
            "quoted_in": self.other_symbol,
            "price_usd": round_price(self.price_usd),
            "depth_usd": round(self.depth_usd, 2),
            "liquidity_usd": round(self.liquidity_usd, 2),
            "base_side_usd": round(self.base_side_usd, 2),
            "quote_side_usd": round(self.quote_side_usd, 2),
            "volume_24h_usd": round(self.volume_24h_usd, 2),
            "turn_ratio": self.turn_ratio,
            "price_change_24h_pct": self.price_change_24h_pct,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "labels": list(self.labels),
            "stable_quote": self.stable_quote,
            "url": self.url,
        }


def build_pool(raw: dict, token_address: str) -> Pool | None:
    """Normalise one DexScreener pair, or return None if it is not about us.

    ``priceUsd`` is the base token's price, so when the queried token sits on the
    quote side its price has to be recovered as ``priceUsd / priceNative``. The
    earlier version of this code read ``priceUsd`` unconditionally and reported a
    stablecoin at $0.0026.
    """
    base = raw.get("baseToken") or {}
    quote = raw.get("quoteToken") or {}
    base_address = str(base.get("address") or "")
    quote_address = str(quote.get("address") or "")
    wanted = token_address.lower()

    if base_address.lower() == wanted:
        token_is_base = True
        token_symbol = str(base.get("symbol") or "")
        other_symbol = str(quote.get("symbol") or "")
        other_address = quote_address
    elif quote_address.lower() == wanted:
        token_is_base = False
        token_symbol = str(quote.get("symbol") or "")
        other_symbol = str(base.get("symbol") or "")
        other_address = base_address
    else:
        return None

    price_usd = number(raw.get("priceUsd"))
    price_native = number(raw.get("priceNative"))
    if not token_is_base:
        if price_native <= 0:
            return None
        price_usd = price_usd / price_native
    if price_usd <= 0:
        return None

    liquidity = raw.get("liquidity") or {}
    base_units = number(liquidity.get("base"))
    quote_units = number(liquidity.get("quote"))
    base_price = number(raw.get("priceUsd"))
    # The pair is quoted as base/quote, so units of the quote token are worth
    # priceUsd/priceNative each, whoever the token in the request happens to be.
    quote_price = base_price / price_native if price_native else 0.0
    base_side = base_units * base_price
    quote_side = quote_units * quote_price

    volume = raw.get("volume") or {}
    change = raw.get("priceChange") or {}
    created = raw.get("pairCreatedAt")
    created_at = (
        datetime.fromtimestamp(number(created) / 1000.0, tz=timezone.utc)
        if number(created) > 0
        else None
    )
    labels = raw.get("labels") or []
    chain = str(raw.get("chainId") or "")
    pair_address = str(raw.get("pairAddress") or "")
    url = str(raw.get("url") or f"https://dexscreener.com/{chain}/{pair_address}")

    return Pool(
        chain=chain,
        dex=str(raw.get("dexId") or ""),
        pair_address=pair_address,
        token_symbol=token_symbol,
        token_address=base_address if token_is_base else quote_address,
        other_symbol=other_symbol,
        other_address=other_address,
        price_usd=price_usd,
        base_side_usd=base_side,
        quote_side_usd=quote_side,
        volume_24h_usd=number(volume.get("h24")),
        price_change_24h_pct=(
            round(number(change.get("h24")), 2) if change.get("h24") is not None else None
        ),
        created_at=created_at,
        labels=tuple(str(label) for label in labels),
        url=url,
    )


def pools_for(raw_pairs: list[dict], token_address: str) -> list[Pool]:
    pools = [build_pool(pair, token_address) for pair in raw_pairs]
    return [pool for pool in pools if pool is not None]


def rank_pools(pools: list[Pool]) -> list[Pool]:
    """Deepest first, with a stablecoin quote winning ties.

    Depth leads because preferring a stable quote regardless of depth picks a
    PEPE/USDC pool holding seventy dollars over a PEPE/WETH pool holding eleven
    million, and then reports the seventy-dollar pool's price impact as the
    price of commerce. A stable quote is a convenience, not a reason.
    """
    return sorted(pools, key=lambda pool: (pool.depth_usd, pool.stable_quote), reverse=True)


def choose_pool(pools: list[Pool]) -> Pool | None:
    """The pool a comparable USD price comes from: the deepest, stable on ties."""
    if not pools:
        return None
    return max(pools, key=lambda pool: (pool.depth_usd, pool.stable_quote))


# --------------------------------------------------------------------------- #
# Centralised reference price
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Quote:
    """Best bid and ask on one centralised venue, for one symbol."""

    venue: str
    symbol: str
    bid: float
    ask: float
    turnover_usd: float | None = None

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2.0

    @property
    def spread_bps(self) -> float | None:
        if self.bid <= 0 or self.ask <= 0 or self.ask < self.bid:
            return None
        return round(10_000.0 * (self.ask - self.bid) / self.mid, 2)

    def as_dict(self) -> dict[str, object]:
        return {
            "venue": self.venue,
            "pair": self.symbol,
            "bid": round_price(self.bid),
            "ask": round_price(self.ask),
            "mid": round_price(self.mid),
            "spread_bps": self.spread_bps,
            "turnover_usd_24h": (
                round(self.turnover_usd, 2) if self.turnover_usd is not None else None
            ),
        }


def build_quote(venue: str, symbol: str, bid: float, ask: float,
                turnover: float | None) -> Quote | None:
    """A venue row becomes a quote only if both sides exist and make sense."""
    if bid <= 0 or ask <= 0 or ask < bid:
        return None
    return Quote(venue=venue, symbol=symbol, bid=bid, ask=ask, turnover_usd=turnover)


# --------------------------------------------------------------------------- #
# Identity
# --------------------------------------------------------------------------- #

IDENTITY_PINNED = "pinned"
IDENTITY_PRICE = "price_match"
IDENTITY_MISMATCH = "mismatch"
IDENTITY_NO_REFERENCE = "no_reference"


def identity_state(pool_price: float, reference_price: float | None, *,
                   pinned: bool, tolerance_pct: float = IDENTITY_TOLERANCE_PCT) -> str:
    """How well the DEX price is tied to the asset the CEX quotes.

    ``pinned`` means the contract address is the one this project has verified
    for that asset, which is proof. Without a pin the only evidence available is
    that the pool trades at the same price as the liquid venue -- strong, but not
    proof, because a copycat can track a price on purpose.
    """
    if reference_price is None or reference_price <= 0:
        return IDENTITY_NO_REFERENCE
    gap_pct = abs(100.0 * (pool_price / reference_price - 1.0))
    if gap_pct > tolerance_pct:
        return IDENTITY_MISMATCH
    return IDENTITY_PINNED if pinned else IDENTITY_PRICE


# --------------------------------------------------------------------------- #
# The comparison itself
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Leg:
    """One way round: buy on A, sell on B, with fees and impact charged."""

    direction: str
    entry_price: float
    exit_price: float
    impact_bps: float | None
    gross_bps: float
    fees_bps: float
    net_bps: float

    @property
    def profitable(self) -> bool:
        return self.net_bps > 0

    def as_dict(self) -> dict[str, object]:
        return {
            "direction": self.direction,
            "entry_price": round_price(self.entry_price),
            "exit_price": round_price(self.exit_price),
            "impact_bps": self.impact_bps,
            "gross_bps": round_bps(self.gross_bps),
            "fees_bps": round_bps(self.fees_bps),
            "net_bps": round_bps(self.net_bps),
            "profitable": self.profitable,
        }


def dex_to_cex(pool: Pool, quote: Quote, size_usd: float, *, dex_fee_bps: float,
               cex_fee_bps: float) -> Leg:
    """Buy the token on the DEX with dollars, sell it on the CEX at the bid."""
    impact = pool.impact_bps(size_usd, buy=True)
    entry = pool.price_usd * (1.0 + (impact or 0.0) / 10_000.0)
    fees = dex_fee_bps + cex_fee_bps
    gross = 10_000.0 * (quote.bid / entry - 1.0) if entry > 0 else 0.0
    return Leg("dex_to_cex", entry, quote.bid, impact, gross, fees, gross - fees)


def cex_to_dex(pool: Pool, quote: Quote, size_usd: float, *, dex_fee_bps: float,
               cex_fee_bps: float) -> Leg:
    """Buy the token on the CEX at the ask, sell it into the DEX pool."""
    impact = pool.impact_bps(size_usd, buy=False)
    exit_price = pool.price_usd * (1.0 - (impact or 0.0) / 10_000.0)
    fees = dex_fee_bps + cex_fee_bps
    gross = 10_000.0 * (exit_price / quote.ask - 1.0) if quote.ask > 0 else 0.0
    return Leg("cex_to_dex", quote.ask, exit_price, impact, gross, fees, gross - fees)


def legs_for(pool: Pool, quote: Quote, size_usd: float, *, dex_fee_bps: float,
             cex_fee_bps: float) -> dict[str, Leg]:
    return {
        "dex_to_cex": dex_to_cex(pool, quote, size_usd, dex_fee_bps=dex_fee_bps,
                                 cex_fee_bps=cex_fee_bps),
        "cex_to_dex": cex_to_dex(pool, quote, size_usd, dex_fee_bps=dex_fee_bps,
                                 cex_fee_bps=cex_fee_bps),
    }


def mid_spread_bps(pool: Pool, quote: Quote) -> float:
    """The naive number every other tool shows: mid against mid, no costs."""
    return round(10_000.0 * (pool.price_usd / quote.mid - 1.0), 2)


def breakeven_usd(pool: Pool, quote: Quote, *, dex_fee_bps: float,
                  cex_fee_bps: float) -> float | None:
    """The largest size that still clears zero after fees and impact.

    Buying on the DEX and selling at the bid, the fill is ``p (1 + S/y)`` and the
    trade pays ``bid / (p (1 + S/y)) - 1 - fees``. Setting that to zero gives
    ``S = y (bid / (p (1 + fees)) - 1)``. If the bracket is not positive there is
    no size at which the trade pays, and the answer is zero rather than negative.
    """
    if pool.quote_side_usd <= 0 or quote.bid <= 0 or pool.price_usd <= 0:
        return None
    fees = 1.0 + (dex_fee_bps + cex_fee_bps) / 10_000.0
    bracket = quote.bid / (pool.price_usd * fees) - 1.0
    if bracket <= 0:
        return 0.0
    return round(pool.quote_side_usd * bracket, 2)


VERDICT_CAPTURABLE = "capturable_in_theory"
VERDICT_MARGINAL = "marginal"
VERDICT_NONE = "no_edge"


def verdict(best_net_bps: float | None) -> str:
    if best_net_bps is None:
        return VERDICT_NONE
    if best_net_bps >= MARGINAL_BPS:
        return VERDICT_CAPTURABLE
    if best_net_bps > 0:
        return VERDICT_MARGINAL
    return VERDICT_NONE


def suspicion(pool: Pool, quote: Quote, *, min_depth_usd: float) -> list[str]:
    """Why a row deserves a second look, in the order a reader cares about."""
    flags: list[str] = []
    gap = abs(10_000.0 * (pool.price_usd / quote.mid - 1.0))
    if gap > WIDE_SPREAD_BPS:
        flags.append("wide_spread")
    if pool.depth_usd < min_depth_usd:
        flags.append("thin_pool")
    if not pool.stable_quote:
        flags.append("not_stable_quoted")
    if pool.volume_24h_usd <= 0:
        flags.append("no_volume")
    return flags


# --------------------------------------------------------------------------- #
# Rows
# --------------------------------------------------------------------------- #


@dataclass
class Comparison:
    """One pool against one venue, both directions, plus the honesty fields."""

    pool: Pool
    quote: Quote
    legs: dict[str, Leg]
    identity: str
    identity_gap_pct: float | None
    breakeven_usd: float | None
    flags: list[str] = field(default_factory=list)

    @property
    def best_leg(self) -> Leg:
        return max(self.legs.values(), key=lambda leg: leg.net_bps)

    @property
    def best_net_bps(self) -> float:
        return self.best_leg.net_bps

    @property
    def usable(self) -> bool:
        """A comparison that a reader may act on at all."""
        return self.identity in {IDENTITY_PINNED, IDENTITY_PRICE}

    def as_dict(self) -> dict[str, object]:
        return {
            "venue": self.quote.venue,
            "pair": self.quote.symbol,
            "identity": self.identity,
            "identity_gap_pct": self.identity_gap_pct,
            "mid_spread_bps": mid_spread_bps(self.pool, self.quote),
            "legs": {name: leg.as_dict() for name, leg in self.legs.items()},
            "best_direction": self.best_leg.direction,
            "best_net_bps": round_bps(self.best_net_bps),
            "breakeven_usd": self.breakeven_usd,
            "verdict": verdict(self.best_net_bps) if self.usable else "unverified",
            "flags": list(self.flags),
        }


def compare(pool: Pool, quote: Quote, *, size_usd: float, dex_fee_bps: float,
            cex_fee_bps: float, reference_price: float | None,
            pinned: bool, min_depth_usd: float) -> Comparison:
    legs = legs_for(pool, quote, size_usd, dex_fee_bps=dex_fee_bps,
                    cex_fee_bps=cex_fee_bps)
    state = identity_state(pool.price_usd, reference_price, pinned=pinned)
    gap = safe_pct(pool.price_usd, reference_price) if reference_price else None
    return Comparison(
        pool=pool,
        quote=quote,
        legs=legs,
        identity=state,
        identity_gap_pct=gap,
        breakeven_usd=breakeven_usd(pool, quote, dex_fee_bps=dex_fee_bps,
                                    cex_fee_bps=cex_fee_bps),
        flags=suspicion(pool, quote, min_depth_usd=min_depth_usd),
    )


def best_comparison(comparisons: list[Comparison]) -> Comparison | None:
    """The row worth reading: verified identity first, then the widest net edge."""
    usable = [row for row in comparisons if row.usable]
    pool = usable or comparisons
    if not pool:
        return None
    return max(pool, key=lambda row: row.best_net_bps)


def summarise(rows: list[Comparison]) -> dict[str, object]:
    """Counts a reader needs before trusting a scan."""
    return {
        "venues_compared": len(rows),
        "verified_identity": sum(1 for row in rows if row.identity == IDENTITY_PINNED),
        "price_matched": sum(1 for row in rows if row.identity == IDENTITY_PRICE),
        "unverified": sum(1 for row in rows if not row.usable),
        "with_positive_net": sum(1 for row in rows if row.usable and row.best_net_bps > 0),
        "wide_spread_flags": sum(1 for row in rows if "wide_spread" in row.flags),
    }
