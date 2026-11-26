"""Contract addresses that were checked against the venue, and the default scan.

An address in this table is the only hard evidence of identity the server has:
the pool holds *this* contract, and this contract trades at the same price as the
centralised pair for the same asset. Every entry below was confirmed on
2026-11-26 by fetching the token's pools and comparing the best price with the
Bybit spot price -- the gap printed in ``evidence`` is that measurement, not an
assumption. A ticker alone is not evidence: on the same day a search for ``BTC``
returned pools of a token called BTC trading at $0.0000024.

Adding an entry means running that check again; see ``_diag/probe_dexcex4.py``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Pin:
    """A contract address that is known to be the asset behind a CEX ticker."""

    symbol: str          # the centralised ticker this contract is the same asset as
    token: str           # what the pool actually holds: wrapped or bridged
    chain: str
    address: str
    evidence: str        # measured price gap against the CEX on the verification date
    verified_on: str = "2026-11-26"


PINS: tuple[Pin, ...] = (
    Pin(
        symbol="BTC",
        token="WBTC",
        chain="ethereum",
        address="0x2260FAC5E5542a773Aa44fBCfeDf7C193bc2C599",
        evidence="best pool 60,988.34 USD against Bybit 60,919.50 (+0.11 %)",
    ),
    Pin(
        symbol="ETH",
        token="WETH",
        chain="ethereum",
        address="0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
        evidence="best pool 1,703.24 USD against Bybit 1,702.32 (+0.05 %)",
    ),
    Pin(
        symbol="SOL",
        token="WSOL",
        chain="solana",
        address="So11111111111111111111111111111111111111112",
        evidence="best pool 71.35 USD against Bybit 71.41 (-0.08 %)",
    ),
    Pin(
        symbol="PEPE",
        token="PEPE",
        chain="ethereum",
        address="0x6982508145454Ce325dDbE47a25d4ec3d2311933",
        evidence="best pool 0.0000035155 USD against Bybit 0.0000035177 (-0.06 %)",
    ),
    Pin(
        symbol="LINK",
        token="LINK",
        chain="ethereum",
        address="0x514910771AF9Ca656af840dff83E8264EcF986CA",
        evidence="best pool 11.484 USD against Bybit 11.514 (-0.26 %)",
    ),
    Pin(
        symbol="UNI",
        token="UNI",
        chain="ethereum",
        address="0x1f9840a85d5aF5bf1D1762F925BDADdC4201F984",
        evidence="best pool 5.1819 USD against Bybit 5.1789 (+0.06 %)",
    ),
)

BY_SYMBOL: dict[str, Pin] = {pin.symbol.upper(): pin for pin in PINS}
BY_ADDRESS: dict[tuple[str, str], Pin] = {
    (pin.chain.lower(), pin.address.lower()): pin for pin in PINS
}

# Chains worth asking about when a bare address arrives without a chain name.
# Ordered by how often they answer, and short so a lookup stays under a second.
EVM_CHAINS: tuple[str, ...] = ("ethereum", "base", "bsc", "arbitrum")
SOLANA_CHAINS: tuple[str, ...] = ("solana",)

# Symbols the default scan asks about. Pinned ones resolve by address; the rest go
# through the price-agreement check, so a ticker that only exists as a copycat
# comes back refused instead of producing a 99.99 % "opportunity".
DEFAULT_SCAN: tuple[str, ...] = (
    "BTC", "ETH", "SOL", "PEPE", "LINK", "UNI",
    "JUP", "WIF", "BONK", "RAY", "DOGE", "XRP",
)

MAX_SCAN = 20


def pin_for(query: str, chain: str | None = None) -> Pin | None:
    """A pin for a ticker, or for an address on a named chain."""
    text = query.strip()
    if text.startswith("0x") or (chain in SOLANA_CHAINS):
        key = ((chain or "").lower(), text.lower())
        return BY_ADDRESS.get(key)
    return BY_SYMBOL.get(text.upper())


def looks_like_address(text: str) -> bool:
    """A 0x-prefixed EVM address, or a base58 mint that is far too long for a ticker."""
    if text.startswith("0x"):
        return len(text) == 42
    return 32 <= len(text) <= 44 and text.isalnum()


def chains_for(address: str) -> tuple[str, ...]:
    if address.startswith("0x"):
        return EVM_CHAINS
    return SOLANA_CHAINS
