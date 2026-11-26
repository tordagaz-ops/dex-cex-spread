"""Turning a ticker or an address into "this contract, at this price, on this chain".

The hard part of a DEX/CEX comparison is not the arithmetic, it is agreeing on
what the ticker means. This module is where that decision is made and written
down, because every tool that gets it wrong silently reports a 99.99 % spread on a
token that merely shares a name with the asset the exchange lists.

Three sources of evidence, strongest first:

1. **A pin.** The address is the contract this project verified for that asset.
2. **Price agreement.** No pin, but the pool trades within ``IDENTITY_TOLERANCE_PCT``
   of the centralised price. A copycat can track a price on purpose, so this is
   evidence, not proof, and it is reported as such.
3. **Nothing.** Then no spread is computed. The candidates are still returned with
   their prices, so the refusal is visible and the reason is auditable.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import pins
from .spread import (
    IDENTITY_MISMATCH,
    IDENTITY_NO_REFERENCE,
    IDENTITY_PINNED,
    IDENTITY_PRICE,
    IDENTITY_TOLERANCE_PCT,
    Pool,
    Quote,
    choose_pool,
    identity_state,
    pools_for,
    round_price,
)

KIND_SYMBOL = "symbol"
KIND_ADDRESS = "address"

REASON_OK = "resolved"
REASON_PINNED = "pinned"
REASON_PRICE = "price_match"
REASON_MISMATCH = "identity_mismatch"
REASON_NO_POOL = "no_pool"
REASON_NO_REFERENCE = "no_cex_reference"
REASON_BAD_QUERY = "bad_query"


@dataclass
class Candidate:
    """One contract that claims the ticker, with the evidence around it."""

    chain: str
    address: str
    symbol: str
    price_usd: float
    pool: Pool | None
    pools: int
    depth_usd: float
    volume_24h_usd: float
    gap_pct: float | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "chain": self.chain,
            "address": self.address,
            "symbol": self.symbol,
            "price_usd": round_price(self.price_usd),
            "gap_vs_cex_pct": self.gap_pct,
            "pools": self.pools,
            "depth_usd": round(self.depth_usd, 2),
            "volume_24h_usd": round(self.volume_24h_usd, 2),
            "best_pool": self.pool.as_dict() if self.pool else None,
        }


@dataclass
class Resolution:
    """What the query means, and how firmly that is known."""

    kind: str
    query: str
    symbol: str
    token_symbol: str
    chain: str
    address: str
    pinned: bool
    identity: str
    pools: list[Pool] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    reference: Quote | None = None
    reason: str = REASON_OK

    @property
    def pool(self) -> Pool | None:
        return self.pools[0] if self.pools else None

    @property
    def usable(self) -> bool:
        return (self.pool is not None
                and self.identity in {IDENTITY_PINNED, IDENTITY_PRICE})

    def as_dict(self) -> dict[str, object]:
        return {
            "query": self.query,
            "kind": self.kind,
            "symbol": self.symbol,
            "token_symbol": self.token_symbol,
            "chain": self.chain,
            "address": self.address,
            "identity": self.identity,
            "pinned": self.pinned,
            "reason": self.reason,
            "reference": self.reference.as_dict() if self.reference else None,
            "candidates": [candidate.as_dict() for candidate in self.candidates],
        }


def best_reference(books: dict[str, dict[str, Quote]], symbol: str) -> Quote | None:
    """The reference quote for a ticker: the deepest book wins.

    Turnover is the only comparable measure across the three venues; Binance's
    ticker endpoint does not carry it, so a venue without turnover loses a tie
    against one with it rather than being excluded.
    """
    key = symbol.upper()
    found = [book[key] for book in books.values() if key in book]
    if not found:
        return None
    return max(found, key=lambda quote: (quote.turnover_usd or 0.0, -quote.spread_bps or 0.0))


def _candidates(pairs: list[dict], symbol: str) -> list[Candidate]:
    """Group pairs by (chain, contract) and keep the best pool of each."""
    wanted = symbol.upper()
    grouped: dict[tuple[str, str], list[Pool]] = {}
    for pair in pairs:
        base = pair.get("baseToken") or {}
        if str(base.get("symbol") or "").upper() != wanted:
            continue
        address = str(base.get("address") or "")
        chain = str(pair.get("chainId") or "")
        if not address or not chain:
            continue
        pools = pools_for([pair], address)
        if pools:
            grouped.setdefault((chain, address), []).extend(pools)

    candidates: list[Candidate] = []
    for (chain, address), pools in grouped.items():
        best = choose_pool(pools)
        if best is None:
            continue
        candidates.append(Candidate(
            chain=chain,
            address=address,
            symbol=best.token_symbol,
            price_usd=best.price_usd,
            pool=best,
            pools=len(pools),
            depth_usd=sum(pool.depth_usd for pool in pools),
            volume_24h_usd=sum(pool.volume_24h_usd for pool in pools),
        ))
    return candidates


def _pick(candidates: list[Candidate], reference: Quote | None) -> Candidate | None:
    """The candidate that is the same asset, if any candidate can be."""
    if not candidates:
        return None
    if reference is None:
        return max(candidates, key=lambda c: c.depth_usd)
    for candidate in candidates:
        candidate.gap_pct = round(100.0 * (candidate.price_usd / reference.mid - 1.0), 4)
    agreeing = [c for c in candidates
                if abs(c.gap_pct or 999.0) <= IDENTITY_TOLERANCE_PCT]
    if not agreeing:
        return None
    return min(agreeing, key=lambda c: (abs(c.gap_pct or 0.0), -c.depth_usd))


async def resolve(dex, query: str, *, chain: str | None,
                  books: dict[str, dict[str, Quote]],
                  max_candidates: int = 6) -> Resolution:
    """Resolve ``query`` to one contract, or explain why that cannot be done."""
    text = (query or "").strip()
    if not text:
        return Resolution(KIND_SYMBOL, text, "", "", "", "", False,
                          IDENTITY_NO_REFERENCE, reason=REASON_BAD_QUERY)

    if pins.looks_like_address(text):
        return await _resolve_address(dex, text, chain, books, max_candidates)
    return await _resolve_symbol(dex, text, books, max_candidates)


async def _resolve_symbol(dex, symbol: str, books, max_candidates: int) -> Resolution:
    upper = symbol.upper()
    pin = pins.BY_SYMBOL.get(upper)
    reference = best_reference(books, upper if pin is None else pin.symbol)

    if pin is not None:
        pairs = await dex.token_pairs(pin.chain, pin.address)
        pools = pools_for(pairs, pin.address)
        if not pools:
            return Resolution(KIND_SYMBOL, symbol, pin.symbol, pin.token, pin.chain,
                              pin.address, True, IDENTITY_NO_REFERENCE,
                              reference=reference, reason=REASON_NO_POOL)
        pools.sort(key=lambda pool: (pool.depth_usd, pool.stable_quote), reverse=True)
        best = pools[0]
        state = identity_state(best.price_usd, reference.mid,
                               pinned=True) if reference else IDENTITY_NO_REFERENCE
        return Resolution(
            KIND_SYMBOL, symbol, pin.symbol, best.token_symbol, pin.chain, pin.address,
            True, state, pools=pools, reference=reference,
            reason=REASON_PINNED if state != IDENTITY_MISMATCH else REASON_MISMATCH,
            candidates=[Candidate(pin.chain, pin.address, best.token_symbol,
                                  best.price_usd, best, len(pools),
                                  sum(p.depth_usd for p in pools),
                                  sum(p.volume_24h_usd for p in pools))],
        )

    pairs = await dex.search(upper)
    candidates = _candidates(pairs, upper)
    chosen = _pick(candidates, reference)
    candidates.sort(key=lambda c: (abs(c.gap_pct or 999.0), -c.depth_usd))
    kept = candidates[:max_candidates]

    if chosen is None:
        # Nothing found and nothing to compare against are different answers: a
        # ticker with no pool anywhere is a fact about the ticker, not a missing
        # reference price, and the note the caller reads must say which one.
        if not candidates:
            reason = REASON_NO_POOL
            state = IDENTITY_NO_REFERENCE
        else:
            reason = REASON_NO_REFERENCE if reference is None else REASON_MISMATCH
            state = IDENTITY_NO_REFERENCE if reference is None else IDENTITY_MISMATCH
        return Resolution(KIND_SYMBOL, symbol, upper, upper, "", "", False, state,
                          candidates=kept, reference=reference, reason=reason)

    pools = [chosen.pool] if chosen.pool else []
    state = identity_state(chosen.price_usd, reference.mid,
                           pinned=False) if reference else IDENTITY_NO_REFERENCE
    return Resolution(KIND_SYMBOL, symbol, upper, chosen.symbol, chosen.chain,
                      chosen.address, False, state, pools=pools, candidates=kept,
                      reference=reference, reason=REASON_PRICE)


async def _resolve_address(dex, address: str, chain: str | None, books,
                           max_candidates: int) -> Resolution:
    chains = (chain,) if chain else pins.chains_for(address)
    pairs: list[dict] = []
    used = chains[0]
    for candidate_chain in chains:
        pairs = await dex.token_pairs(candidate_chain, address)
        if pairs:
            used = candidate_chain
            break
    pools = pools_for(pairs, address)
    pin = pins.BY_ADDRESS.get((used.lower(), address.lower()))

    if not pools:
        return Resolution(KIND_ADDRESS, address, "", "", used, address, pin is not None,
                          IDENTITY_NO_REFERENCE, reason=REASON_NO_POOL)

    pools.sort(key=lambda pool: (pool.depth_usd, pool.stable_quote), reverse=True)
    best = pools[0]
    quote_symbol = (pin.symbol if pin else best.token_symbol)
    reference = best_reference(books, quote_symbol)
    state = identity_state(best.price_usd, reference.mid,
                           pinned=pin is not None) if reference else IDENTITY_NO_REFERENCE
    reason = (REASON_PINNED if pin and state != IDENTITY_MISMATCH
              else REASON_PRICE if state == IDENTITY_PRICE
              else REASON_NO_REFERENCE if reference is None
              else REASON_MISMATCH)
    return Resolution(
        KIND_ADDRESS, address, quote_symbol, best.token_symbol, used, address,
        pin is not None, state, pools=pools, reference=reference, reason=reason,
        candidates=[Candidate(used, address, best.token_symbol, best.price_usd, best,
                              len(pools), sum(p.depth_usd for p in pools),
                              sum(p.volume_24h_usd for p in pools))][:max_candidates],
    )
