"""Layer 4: the real venues, marked ``live`` and excluded by default.

Run with ``pytest -m live``. These tests assert the contract, never a price: a
price that moves is not a defect, and a test that fails when the market moves is
a test nobody runs.
"""

from __future__ import annotations

import pytest

from mcp_dex_cex_spread import pins

from . import helpers
from .helpers import call, live_session

pytestmark = pytest.mark.live

#: One ticker per shape of the problem: pinned blue chip, pinned memecoin,
#: unpinned token, and a token with no pool anywhere.
PINS = ("BTC", "ETH", "PEPE")
UNPINNED = "WIF"
ABSENT = "ZZZZQQ"


async def test_the_three_venues_answer_right_now():
    async with live_session() as client:
        payload = await call(client, "list_venues")
    assert payload["status"] == "ready"
    answered = [row for row in payload["venues"] if row["probe"]["ok"]]
    assert len(answered) >= 2, payload["venues"]
    for row in answered:
        assert row["probe"]["symbols"] > 100


@pytest.mark.parametrize("ticker", PINS)
async def test_a_pin_still_resolves_to_its_recorded_contract(ticker):
    async with live_session() as client:
        payload = await call(client, "resolve_token", query=ticker)
    token = payload["token"]
    assert token["address"].lower() == pins.BY_SYMBOL[ticker].address.lower()
    assert token["identity"] in ("pinned", "mismatch")
    assert payload["pools_found"] >= 1


async def test_a_pin_is_within_the_identity_tolerance_of_the_exchange_today():
    """The pins were verified on 2026-11-26; a market that moved is still the asset."""
    async with live_session() as client:
        payload = await call(client, "compare_price", query="PEPE")
    assert payload["status"] == "resolved"
    best = payload["best"]
    assert best is not None
    assert abs(best["identity_gap_pct"]) < 25.0
    assert best["venue"] in helpers.VENUES
    for row in payload["comparisons"]:
        assert row["bid"] > 0 and row["ask"] >= row["bid"]


async def test_an_unpinned_ticker_is_identified_by_price_today():
    async with live_session() as client:
        payload = await call(client, "resolve_token", query=UNPINNED, candidates=8)
    assert payload["status"] in ("resolved", "refused", "no_reference")
    assert payload["token"]["candidates"] or payload["status"] == "no_pool"


async def test_a_token_that_does_not_exist_is_answered_not_raised():
    async with live_session() as client:
        payload = await call(client, "resolve_token", query=ABSENT)
    assert payload["status"] == "no_pool"
    assert "error" not in payload


async def test_a_scan_produces_at_least_one_comparison_from_real_books():
    async with live_session() as client:
        payload = await call(client, "scan_spreads", symbols="PEPE,ETH,SOL", limit=5)
    assert payload["status"] == "scanned"
    assert payload["scan"]["requested"] == 3
    assert payload["scan"]["rows"] >= 1, payload["notes"]
    for row in payload["rows"]:
        assert row["depth_usd"] > 0
        assert row["verdict"] in ("capturable_in_theory", "marginal", "no_edge")


async def test_pool_liquidity_reaches_the_documented_endpoint():
    async with live_session() as client:
        payload = await call(client, "pool_liquidity", query="ETH", limit=5)
    assert payload["pools"], payload["notes"]
    assert payload["pools"][0]["depth_usd"] > 0
    assert payload["pools"][0]["impact"]["1m"]["buy_bps"] is not None


async def test_the_refusal_path_holds_on_live_data():
    """Whatever today's copycat is, a mismatch must never become a spread."""
    async with live_session() as client:
        payload = await call(client, "compare_price", query=UNPINNED)
    if payload.get("status") == "refused":
        assert payload["comparisons"] == []
        assert payload["best"] is None
    else:
        assert payload.get("comparisons") is not None
