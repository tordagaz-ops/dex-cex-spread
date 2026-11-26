"""The arithmetic, tested without a server, a socket or a fixture.

Every number the README quotes comes out of these functions, so the tests here
pin the formulas to a hand calculation rather than to whatever the code happens
to produce. The fixture-backed tests at the bottom are the only ones that read
the recording, and they exist to prove the recorded shapes still fit the parser.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from mcp_dex_cex_spread import pins
from mcp_dex_cex_spread.i18n import MESSAGES, Locale, detect_locale
from mcp_dex_cex_spread.spread import (
    IDENTITY_MISMATCH,
    IDENTITY_NO_REFERENCE,
    IDENTITY_PINNED,
    IDENTITY_PRICE,
    MARGINAL_BPS,
    VERDICT_CAPTURABLE,
    VERDICT_MARGINAL,
    VERDICT_NONE,
    Pool,
    Quote,
    breakeven_usd,
    build_pool,
    build_quote,
    cex_to_dex,
    choose_pool,
    compare,
    identity_state,
    legs_for,
    mid_spread_bps,
    pools_for,
    round_price,
    safe_pct,
    suspicion,
    verdict,
)
from mcp_dex_cex_spread.venues import build_venue

from .helpers import RECORDED_NOW, entries

USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
WETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
PEPE = "0x6982508145454Ce325dDbE47a25d4ec3d2311933"
GRANT = "0x1111111111111111111111111111111111111111"


def pair(base, base_address, quote, quote_address, *, price_usd, price_native,
         base_units, quote_units, volume=1_000_000.0, chain="ethereum",
         dex="uniswap", pair_address="0xpair", change=1.0, created=1700000000000,
         labels=("v3",), url=None):
    """One DexScreener pair, shaped the way the venue sends it."""
    return {
        "chainId": chain,
        "dexId": dex,
        "url": url or f"https://dexscreener.com/{chain}/{pair_address}",
        "pairAddress": pair_address,
        "labels": list(labels),
        "baseToken": {"symbol": base, "address": base_address},
        "quoteToken": {"symbol": quote, "address": quote_address},
        "priceNative": str(price_native),
        "priceUsd": str(price_usd),
        "liquidity": {"base": base_units, "quote": quote_units, "usd": 0},
        "volume": {"h24": volume},
        "priceChange": {"h24": change},
        "pairCreatedAt": created,
    }


def weth_pool(price=3_000.0, weth_units=1_000.0, usdc_units=3_000_000.0,
              volume=1_000_000.0, chain="ethereum"):
    """WETH/USDC with WETH as the base: ``priceNative`` is USDC per WETH.

    So the base side is ``weth_units * price`` and the quote side is
    ``usdc_units * price / priceNative``, which is ``usdc_units`` at par.
    """
    return build_pool(
        pair("WETH", WETH, "USDC", USDC, price_usd=price, price_native=price,
             base_units=weth_units, quote_units=usdc_units, volume=volume,
             chain=chain),
        WETH,
    )


def weth_as_quote(price=3_000.0, usdc_units=3_000_000.0, weth_units=1_000.0):
    """USDC/WETH: the token of interest sits on the quote side."""
    return build_pool(
        pair("USDC", USDC, "WETH", WETH, price_usd=1.0, price_native=1.0 / price,
             base_units=usdc_units, quote_units=weth_units),
        WETH,
    )


def book(venue="bybit", symbol="WETH", bid=3_000.0, ask=3_001.0, turnover=5e6):
    built = build_quote(venue, symbol, bid, ask, turnover)
    assert built is not None
    return built


# -- the numbers ---------------------------------------------------------- #


def test_round_price_keeps_a_memecoin_alive():
    """A token at 2.4e-06 must not be rounded into a free token."""
    assert round_price(2.4e-06) == pytest.approx(2.4e-06)
    assert round_price(2.4e-06) != 0.0
    assert round_price(None) is None


def test_depth_is_the_side_that_cannot_be_inflated():
    """The base side is priced by the token itself, so the quote side is the floor."""
    inflated = build_pool(
        pair("FAKE", "0xdeadbeef", "USDC", USDC, price_usd=3_000.0,
             price_native=3_000.0, base_units=1e9, quote_units=50_000.0),
        "0xdeadbeef",
    )
    assert inflated is not None
    assert inflated.base_side_usd == pytest.approx(3e12)
    assert inflated.quote_side_usd == pytest.approx(50_000.0)
    assert inflated.depth_usd == pytest.approx(50_000.0)
    assert inflated.liquidity_usd == pytest.approx(3e12 + 50_000.0)

    honest = weth_pool()
    assert honest is not None
    assert honest.base_side_usd == pytest.approx(3_000_000.0)
    assert honest.quote_side_usd == pytest.approx(3_000_000.0)
    assert honest.depth_usd == pytest.approx(3_000_000.0)


def test_a_quote_side_token_gets_its_own_price():
    """The orientation bug: priceUsd belongs to the base, so invert it."""
    pool = weth_as_quote(price=3_000.0)
    assert pool is not None
    assert pool.token_symbol == "WETH"
    assert pool.token_address == WETH
    assert pool.other_symbol == "USDC"
    assert pool.price_usd == pytest.approx(3_000.0)
    assert pool.stable_quote is True
    assert pool.depth_usd == pytest.approx(3_000_000.0)


def test_a_stablecoin_does_not_get_its_price_read_backwards():
    """USDC as the quote side of PEPE must stay at one dollar."""
    raw = pair("PEPE", PEPE, "USDC", USDC, price_usd=2.4e-06, price_native=2.4e-06,
               base_units=1e12, quote_units=4_000_000.0)
    pool = build_pool(raw, USDC)
    assert pool is not None
    assert pool.price_usd == pytest.approx(1.0, rel=1e-6)
    assert pool.other_symbol == "PEPE"
    assert pool.stable_quote is False


def test_a_pair_about_someone_else_is_not_ours():
    raw = pair("USDC", USDC, "WETH", WETH, price_usd=1.0, price_native=1 / 3000,
               base_units=1.0, quote_units=1.0)
    assert build_pool(raw, GRANT) is None
    assert pools_for([raw, raw], GRANT) == []


@pytest.mark.parametrize(
    "native",
    [0.0, "0", None, "not-a-number", ""],
)
def test_a_pair_without_its_own_price_is_dropped(native):
    raw = pair("USDC", USDC, "WETH", WETH, price_usd=1.0, price_native=1 / 3000,
               base_units=1.0, quote_units=1.0)
    raw["priceNative"] = native
    assert build_pool(raw, WETH) is None


def test_impact_is_linear_in_size_and_undefined_on_an_empty_side():
    pool = weth_pool()
    assert pool is not None
    assert pool.impact_bps(3_000.0, buy=True) == pytest.approx(10.0)
    assert pool.impact_bps(6_000.0, buy=True) == pytest.approx(20.0)
    assert pool.impact_bps(1_000.0, buy=True) == pytest.approx(10_000.0 * 1_000 / 3e6, abs=0.01)
    assert pool.impact_bps(1_000.0, buy=False) == pytest.approx(10_000.0 * 1_000 / 3e6, abs=0.01)

    empty = build_pool(
        pair("WETH", WETH, "USDC", USDC, price_usd=3_000.0, price_native=3_000.0,
             base_units=5_000.0, quote_units=0.0),
        WETH,
    )
    assert empty is not None
    assert empty.impact_bps(1_000.0, buy=True) is None


def test_turn_ratio_is_volume_over_depth():
    pool = weth_pool(volume=3_000_000.0)
    assert pool is not None
    assert pool.turn_ratio == pytest.approx(1.0)


def test_safe_pct_refuses_a_zero_denominator():
    assert safe_pct(110.0, 100.0) == pytest.approx(10.0)
    assert safe_pct(1.0, 0.0) is None


# -- identity -------------------------------------------------------------- #


@pytest.mark.parametrize(
    "pool_price, reference, pinned, expected",
    [
        (3_000.0, 3_000.0, True, IDENTITY_PINNED),
        (3_000.0, 3_000.0, False, IDENTITY_PRICE),
        (3_000.0, 4_100.0, True, IDENTITY_MISMATCH),
        (3_000.0, 4_100.0, False, IDENTITY_MISMATCH),
        (3_000.0, 2_000.0, False, IDENTITY_MISMATCH),
        (3_000.0, None, False, IDENTITY_NO_REFERENCE),
        (3_000.0, 0.0, True, IDENTITY_NO_REFERENCE),
    ],
)
def test_identity_states(pool_price, reference, pinned, expected):
    assert identity_state(pool_price, reference, pinned=pinned) == expected


def test_identity_tolerance_is_measured_against_the_reference():
    """A quarter of the reference price, either direction, and no further."""
    assert identity_state(100.0, 124.0, pinned=False) == IDENTITY_PRICE
    assert identity_state(100.0, 80.0, pinned=False) == IDENTITY_PRICE
    assert identity_state(100.0, 79.0, pinned=False) == IDENTITY_MISMATCH
    assert identity_state(124.0, 100.0, pinned=False) == IDENTITY_PRICE
    assert identity_state(126.0, 100.0, pinned=False) == IDENTITY_MISMATCH


# -- the trade ------------------------------------------------------------- #


def test_dex_to_cex_charges_the_fees_and_the_impact():
    """Hand check: 1,000 dollars into a 3M quote side, 3,000 spot, 3,030 bid."""
    pool = weth_pool()
    assert pool is not None
    legs = legs_for(pool, book(bid=3_030.0, ask=3_031.0), 1_000.0,
                    dex_fee_bps=30.0, cex_fee_bps=10.0)
    buy = legs["dex_to_cex"]
    impact = 3.33
    entry = 3_000.0 * (1 + impact / 10_000.0)
    assert buy.impact_bps == pytest.approx(impact)
    assert buy.entry_price == pytest.approx(entry)
    assert buy.gross_bps == pytest.approx(10_000.0 * (3_030.0 / entry - 1.0), abs=1e-9)
    assert buy.gross_bps == pytest.approx(96.64, abs=0.05)
    assert buy.fees_bps == pytest.approx(40.0)
    assert buy.net_bps == pytest.approx(buy.gross_bps - 40.0)


def test_the_two_legs_are_mirrors():
    pool = weth_pool()
    assert pool is not None
    ticker = book(bid=2_970.0, ask=2_971.0)
    legs = legs_for(pool, ticker, 1_000.0, dex_fee_bps=30.0, cex_fee_bps=10.0)
    assert set(legs) == {"dex_to_cex", "cex_to_dex"}
    sell = legs["cex_to_dex"]
    assert sell.entry_price == pytest.approx(2_971.0)
    # Selling into the pool fills below the pool mid, which is why the exit is
    # not the 2,970 the ticker shows.
    assert sell.exit_price == pytest.approx(2_999.00, abs=0.01)
    assert sell.exit_price < 3_000.0
    assert sell.gross_bps > 0
    assert legs["dex_to_cex"].gross_bps < 0
    assert cex_to_dex(pool, ticker, 1_000.0, dex_fee_bps=30.0,
                      cex_fee_bps=10.0) == sell


def test_mid_spread_is_the_naive_number_everyone_else_shows():
    pool = weth_pool(price=3_000.0)
    assert pool is not None
    assert mid_spread_bps(pool, book(bid=3_030.0, ask=3_030.0)) == pytest.approx(-99.01, abs=0.01)


def test_breakeven_matches_the_hand_calculation():
    """S = y (bid / (p (1 + fees)) - 1)."""
    pool = weth_pool()
    assert pool is not None
    ticker = book(bid=3_060.0, ask=3_061.0)
    expected = 3_000_000.0 * (3_060.0 / (3_000.0 * 1.004) - 1.0)
    got = breakeven_usd(pool, ticker, dex_fee_bps=30.0, cex_fee_bps=10.0)
    assert got == pytest.approx(round(expected, 2))
    assert got == pytest.approx(47_808.76, abs=1.0)


def test_breakeven_is_zero_when_no_size_pays():
    pool = weth_pool()
    assert pool is not None
    assert breakeven_usd(pool, book(bid=3_000.0, ask=3_001.0),
                         dex_fee_bps=30.0, cex_fee_bps=10.0) == 0.0


def test_breakeven_is_undefined_without_a_quote_side():
    pool = build_pool(
        pair("WETH", WETH, "USDC", USDC, price_usd=3_000.0, price_native=3_000.0,
             base_units=5_000.0, quote_units=0.0),
        WETH,
    )
    assert pool is not None
    assert breakeven_usd(pool, book(), dex_fee_bps=30.0, cex_fee_bps=10.0) is None


def test_verdict_thresholds():
    assert verdict(None) == VERDICT_NONE
    assert verdict(-1.0) == VERDICT_NONE
    assert verdict(0.0) == VERDICT_NONE
    assert verdict(MARGINAL_BPS - 0.01) == VERDICT_MARGINAL
    assert verdict(MARGINAL_BPS) == VERDICT_CAPTURABLE
    assert verdict(MARGINAL_BPS + 100.0) == VERDICT_CAPTURABLE


def test_a_comparison_carries_both_legs_and_a_verdict():
    pool = weth_pool()
    assert pool is not None
    row = compare(pool, book(bid=3_060.0, ask=3_061.0), size_usd=1_000.0,
                  dex_fee_bps=30.0, cex_fee_bps=10.0, reference_price=3_000.0,
                  pinned=False, min_depth_usd=50_000.0)
    payload = row.as_dict()
    assert set(payload) >= {
        "venue", "pair", "identity", "best_direction", "best_net_bps",
        "breakeven_usd", "verdict", "legs", "flags",
    }
    assert payload["identity"] == IDENTITY_PRICE
    assert payload["best_direction"] in ("dex_to_cex", "cex_to_dex")
    assert payload["breakeven_usd"] > 0
    assert row.usable is True


def test_a_refused_comparison_is_not_usable():
    pool = weth_pool()
    assert pool is not None
    row = compare(pool, book(bid=3_060.0, ask=3_061.0), size_usd=1_000.0,
                  dex_fee_bps=30.0, cex_fee_bps=10.0, reference_price=30_000.0,
                  pinned=False, min_depth_usd=50_000.0)
    assert row.usable is False
    assert row.as_dict()["verdict"] == "unverified"


def test_suspicion_names_the_reasons_in_order():
    thin = build_pool(
        pair("WETH", WETH, "USDC", USDC, price_usd=1_000.0, price_native=1_000.0,
             base_units=10.0, quote_units=1_000.0, volume=0.0),
        WETH,
    )
    assert thin is not None
    flags = suspicion(thin, book(bid=9_000.0, ask=9_001.0), min_depth_usd=50_000.0)
    assert flags == ["wide_spread", "thin_pool", "no_volume"]


def test_a_volatile_quote_is_flagged_even_when_it_is_deep():
    pool = build_pool(
        pair("WETH", WETH, "PEPE", PEPE, price_usd=3_000.0, price_native=1.25e9,
             base_units=1_000.0, quote_units=1e12),
        WETH,
    )
    assert pool is not None
    assert pool.stable_quote is False
    assert "not_stable_quoted" in suspicion(pool, book(bid=3_001.0, ask=3_002.0),
                                           min_depth_usd=50_000.0)


# -- the venue shapes ------------------------------------------------------ #


def test_choose_pool_leads_with_depth_and_breaks_ties_on_a_stable_quote():
    """Depth first: preferring a stable quote regardless of depth picked a
    PEPE/USDC pool holding seventy dollars over one holding eleven million."""
    deep_volatile = build_pool(
        pair("WETH", WETH, "PEPE", PEPE, price_usd=3_000.0, price_native=1.25e9,
             base_units=1_000.0, quote_units=1e12),
        WETH,
    )
    shallow_stable = weth_pool(weth_units=200.0, usdc_units=600_000.0)
    assert deep_volatile is not None and shallow_stable is not None
    assert deep_volatile.depth_usd > shallow_stable.depth_usd
    assert choose_pool([deep_volatile, shallow_stable]) is deep_volatile

    deeper_stable = weth_pool(weth_units=3_000.0, usdc_units=9_000_000.0)
    assert deeper_stable is not None
    assert choose_pool([shallow_stable, deeper_stable]) is deeper_stable

    tied_volatile = build_pool(
        pair("WETH", WETH, "PEPE", PEPE, price_usd=3_000.0, price_native=1.25e9,
             base_units=3_000.0, quote_units=3.75e12),
        WETH,
    )
    assert tied_volatile is not None
    assert tied_volatile.depth_usd == pytest.approx(deeper_stable.depth_usd)
    assert choose_pool([tied_volatile, deeper_stable]) is deeper_stable
    assert choose_pool([]) is None


def test_a_crossed_book_is_not_a_quote():
    assert build_quote("bybit", "WETH", 3_001.0, 3_000.0, None) is None
    assert build_quote("bybit", "WETH", 0.0, 3_000.0, None) is None
    assert build_quote("bybit", "WETH", 3_000.0, 3_001.0, None) is not None
    assert Quote("x", "y", 1.0, 2.0).spread_bps == pytest.approx(6666.67, abs=0.01)


def test_the_spot_parser_skips_leveraged_tokens_and_keeps_jup():
    """The real bug: testing for the substring ``UP`` dropped JUP from every book."""
    bybit = build_venue("bybit")
    body = {
        "retCode": 0,
        "result": {
            "list": [
                {"symbol": "BTCUSDT", "bid1Price": "60000", "ask1Price": "60001",
                 "turnover24h": "1000"},
                {"symbol": "BTC3LUSDT", "bid1Price": "10", "ask1Price": "10.1",
                 "turnover24h": "5"},
                {"symbol": "BTCUPUSDT", "bid1Price": "20", "ask1Price": "20.1",
                 "turnover24h": "6"},
                {"symbol": "JUPUSDT", "bid1Price": "0.9", "ask1Price": "0.91",
                 "turnover24h": "7"},
                {"symbol": "ETHUSDC", "bid1Price": "3000", "ask1Price": "3001",
                 "turnover24h": "7"},
                {"symbol": "SOLUSDT", "bid1Price": "0", "ask1Price": "0",
                 "turnover24h": "7"},
            ]
        },
    }
    parsed = bybit.parse(body)
    assert set(parsed) == {"BTC", "JUP"}
    assert parsed["BTC"].bid == pytest.approx(60_000.0)
    assert parsed["BTC"].turnover_usd == pytest.approx(1_000.0)


def test_a_lone_three_l_token_is_dropped_without_its_underlying():
    bybit = build_venue("bybit")
    body = {"result": {"list": [
        {"symbol": "PEPE3LUSDT", "bid1Price": "1", "ask1Price": "1.1",
         "turnover24h": "1"},
    ]}}
    assert bybit.parse(body) == {}


def test_every_venue_parses_the_recording():
    table = entries()
    for name in ("bybit", "okx", "binance"):
        venue = build_venue(name)
        parsed = venue.parse(table[venue.url]["body"])
        assert parsed, f"{name} parsed to nothing"
        assert all(q.bid > 0 and q.ask >= q.bid for q in parsed.values())
        assert "BTC" in parsed
        assert "JUP" in parsed, f"{name} lost JUP to the leverage filter"


# -- the recording still fits the parser ----------------------------------- #


def test_the_pepe_pool_in_the_recording_parses_at_a_memecoin_price():
    table = entries()
    pin = pins.BY_SYMBOL["PEPE"]
    body = table[f"/token-pairs/v1/{pin.chain}/{pin.address}"]["body"]
    pools = pools_for(body, pin.address)
    assert pools, "the recorded PEPE pools no longer parse"
    for pool in pools:
        assert 1e-07 < pool.price_usd < 1e-03
        assert pool.token_address.lower() == pin.address.lower()
    best = choose_pool(pools)
    assert best is not None
    assert best.depth_usd == max(pool.depth_usd for pool in pools)


def test_the_cold_address_was_recorded_as_an_empty_list():
    """An unknown address is a 200 with no pools, not a 404 and not a crash."""
    table = entries()
    entry = table["/token-pairs/v1/ethereum/0x0000000000000000000000000000000000000001"]
    assert entry["status"] == 200
    assert entry["body"] == []


# -- the locale ------------------------------------------------------------ #


def test_locale_detection_never_splits_a_string_into_characters():
    assert detect_locale("ru-RU") == "ru"
    assert detect_locale("es_MX") == "es"
    assert detect_locale(["de-DE", "es-ES"]) == "es"
    assert detect_locale("de-DE") == "en"
    assert detect_locale(None) in ("en", "es", "ru")


def test_a_missing_key_falls_back_to_english():
    loc = Locale("ru")
    loc._table = {k: v for k, v in loc._table.items() if k != "err.empty_query"}
    assert loc.t("err.empty_query") == MESSAGES["en"]["err.empty_query"]
    assert loc.t("no.such.key") == "no.such.key"


def test_all_three_catalogues_hold_the_same_keys():
    english = set(MESSAGES["en"])
    for code in ("es", "ru"):
        assert set(MESSAGES[code]) == english, f"{code} has drifted from en"


def test_the_frozen_clock_is_the_recording_date():
    assert isinstance(RECORDED_NOW, datetime)
    assert RECORDED_NOW.tzinfo == timezone.utc
    assert RECORDED_NOW.year >= 2026


def test_a_pool_with_no_depth_reports_no_impact():
    lonely = Pool("ethereum", "uniswap", "0xpair", "WETH", WETH, "USDC", USDC,
                  price_usd=3_000.0, base_side_usd=0.0, quote_side_usd=0.0,
                  volume_24h_usd=0.0, price_change_24h_pct=None, created_at=None,
                  labels=(), url="https://dexscreener.com/ethereum/0xpair")
    assert lonely.depth_usd == 0.0
    assert lonely.impact_bps(1_000.0, buy=True) is None
    assert lonely.turn_ratio is None
