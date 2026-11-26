"""The five tools, called through a real MCP client over the recording.

These tests are the contract: what a caller gets, in what shape, and what
happens when the caller is wrong. Nothing here touches the network.
"""

from __future__ import annotations

import pytest

from mcp_dex_cex_spread import pins

from . import helpers
from .helpers import ABSENT, BYBIT_GAP, COLD, call, all_venues_down, recorded_data, session

# -- the registry ---------------------------------------------------------- #


async def test_list_venues_without_a_probe_lists_three_exchanges_and_six_pins():
    async with session() as client:
        payload = await call(client, "list_venues", probe=False)
    assert payload["status"] == "ready"
    assert payload["dex"]["name"] == "dexscreener"
    assert [row["name"] for row in payload["venues"]] == list(helpers.VENUES)
    assert all("probe" not in row for row in payload["venues"])
    assert len(payload["pins"]) == len(pins.PINS)
    assert {pin["symbol"] for pin in payload["pins"]} == {"BTC", "ETH", "SOL", "PEPE",
                                                         "LINK", "UNI"}
    assert payload["scan"]["max"] == pins.MAX_SCAN
    assert payload["scan"]["default"] == list(pins.DEFAULT_SCAN)
    assert any("no venue was called" in note for note in payload["notes"])


async def test_list_venues_probe_proves_each_exchange_answers():
    async with session() as client:
        payload = await call(client, "list_venues")
    for row in payload["venues"]:
        assert row["probe"]["ok"] is True, row
        assert row["probe"]["symbols"] >= 5
        assert row["probe"]["latency_ms"] >= 0


async def test_a_dead_exchange_is_reported_not_raised():
    async with session(data=recorded_data({helpers.VENUE_URLS["okx"]: 503})) as client:
        payload = await call(client, "list_venues")
    by_name = {row["name"]: row for row in payload["venues"]}
    assert by_name["okx"]["probe"]["ok"] is False
    assert by_name["okx"]["probe"]["error"]
    assert by_name["bybit"]["probe"]["ok"] is True


# -- identity -------------------------------------------------------------- #


async def test_a_pinned_ticker_resolves_to_its_contract():
    async with session() as client:
        payload = await call(client, "resolve_token", query="PEPE")
    token = payload["token"]
    assert payload["status"] == "resolved"
    assert token["pinned"] is True
    assert token["identity"] == "pinned"
    assert token["chain"] == "ethereum"
    assert token["address"].lower() == pins.BY_SYMBOL["PEPE"].address.lower()
    assert payload["pools_found"] >= 1
    assert payload["best_pool"]["depth_usd"] > 100_000


async def test_a_lower_case_ticker_still_resolves():
    async with session() as client:
        payload = await call(client, "resolve_token", query="  pepe ")
    assert payload["token"]["address"].lower() == pins.BY_SYMBOL["PEPE"].address.lower()


async def test_a_bare_address_is_an_identity_not_a_search():
    async with session() as client:
        payload = await call(client, "resolve_token", query=pins.BY_SYMBOL["LINK"].address)
    token = payload["token"]
    assert token["kind"] == "address"
    assert token["identity"] == "pinned"
    assert token["symbol"] == "LINK"


@pytest.mark.parametrize("query", [COLD, ABSENT])
async def test_a_token_that_is_not_there_is_no_pool_not_a_crash(query):
    async with session() as client:
        payload = await call(client, "resolve_token", query=query)
    assert payload["status"] == "no_pool"
    assert payload["pools_found"] == 0
    assert "error" not in payload
    assert any("no pool" in note.lower() for note in payload["notes"])


async def test_an_unpinned_ticker_is_identified_by_price_and_says_so():
    async with session() as client:
        payload = await call(client, "resolve_token", query="WIF")
    token = payload["token"]
    assert token["pinned"] is False
    assert token["identity"] in ("price_match", "mismatch")
    assert any("price only" in note.lower() or "priced only" in note.lower()
               for note in payload["notes"]) or token["identity"] == "mismatch"


async def test_a_ticker_with_many_impostors_returns_the_candidates():
    """A search for WIF answers with a score of different contracts."""
    async with session() as client:
        payload = await call(client, "resolve_token", query="WIF", candidates=8)
    candidates = payload["token"]["candidates"]
    assert len(candidates) <= 8
    assert len({candidate["chain"] for candidate in candidates}) > 1
    prices = [candidate["price_usd"] for candidate in candidates]
    assert max(prices) / min(prices) > 100


# -- the gap --------------------------------------------------------------- #


async def test_compare_price_reports_every_exchange_and_the_best_of_them():
    async with session() as client:
        payload = await call(client, "compare_price", query="PEPE")
    assert payload["status"] == "resolved"
    assert payload["size_usd"] == 10_000.0
    assert payload["fees"] == {"dex_fee_bps": 30.0, "cex_fee_bps": 10.0}
    assert len(payload["comparisons"]) == len(helpers.VENUES)
    assert payload["summary"]["venues_compared"] == len(helpers.VENUES)
    best = payload["best"]
    assert best is not None
    assert best["venue"] in helpers.VENUES
    assert best["best_direction"] in ("dex_to_cex", "cex_to_dex")
    assert "legs" in best and "flag_notes" in best and "verdict_note" in best
    assert best["verdict"] in ("capturable_in_theory", "marginal", "no_edge")
    assert best["usable"] is True
    for note in ("fee", "Both directions", "constant-product"):
        assert any(note.lower() in text.lower() for text in payload["notes"]), note


async def test_the_comparisons_are_ranked_by_net_edge():
    async with session() as client:
        payload = await call(client, "compare_price", query="LINK")
    nets = [row["best_net_bps"] for row in payload["comparisons"]]
    assert nets == sorted(nets, reverse=True)


async def test_a_thin_pool_is_reported_and_flagged():
    """WIF on the DEX is a bridged contract in a pool holding a few thousand."""
    async with session() as client:
        payload = await call(client, "compare_price", query="WIF")
    best = payload["best"]
    assert "thin_pool" in best["flags"]
    assert any("below the" in note.lower() for note in best["flag_notes"])
    assert best["depth_usd"] < payload["min_depth_usd"]


async def test_restricting_to_one_exchange_keeps_the_identity_check_general():
    """RAY is on OKX and Binance but not Bybit; identity must not depend on that."""
    async with session() as client:
        payload = await call(client, "compare_price", query=BYBIT_GAP, venue="bybit")
    assert payload["status"] == "resolved"
    assert payload["token"]["identity"] in ("pinned", "price_match")
    assert payload["comparisons"] == []
    assert payload["unlisted_venues"] == ["bybit"]
    assert any("no usdt spot pair" in note.lower() for note in payload["notes"])


async def test_a_query_with_no_pool_is_an_error_with_a_reason():
    async with session() as client:
        payload = await call(client, "compare_price", query=ABSENT)
    assert payload["error"] == "no_pool"
    assert payload["message"]


async def test_a_size_given_as_a_string_is_understood():
    async with session() as client:
        payload = await call(client, "compare_price", query="ETH", size_usd="250,000")
    assert payload["size_usd"] == 250_000.0
    assert payload["best"]["legs"]["dex_to_cex"]["impact_bps"] > 0


async def test_a_bigger_size_widens_the_impact_and_the_breakeven():
    async with session() as client:
        small = await call(client, "compare_price", query="PEPE", size_usd=1_000)
        large = await call(client, "compare_price", query="PEPE", size_usd=500_000)
    assert (large["best"]["legs"]["dex_to_cex"]["impact_bps"]
            > small["best"]["legs"]["dex_to_cex"]["impact_bps"])
    assert large["best"]["breakeven_usd"] >= small["best"]["breakeven_usd"]
    assert large["best"]["best_net_bps"] < small["best"]["best_net_bps"]


async def test_an_impossible_identity_is_refused_not_quoted():
    """Every book moved tenfold: the pool cannot be the asset, so no spread."""
    async with session(data=helpers.distorted_data(10.0)) as client:
        payload = await call(client, "compare_price", query="PEPE")
    assert payload["status"] == "refused"
    assert payload["refused_because"] == "identity_mismatch"
    assert payload["comparisons"] == []
    assert payload["best"] is None
    assert payload["candidates"], "a refusal must show what the ticker could have meant"
    assert any("not the same asset" in note.lower() or "is not" in note.lower()
               for note in payload["notes"])


async def test_a_five_percent_gap_is_still_the_same_asset():
    """The refusal must not fire on a normal basis difference."""
    async with session(data=helpers.distorted_data(1.05)) as client:
        payload = await call(client, "compare_price", query="PEPE")
    assert payload["status"] == "resolved"
    assert payload["best"] is not None
    assert payload["best"]["identity_gap_pct"] is not None


async def test_when_no_exchange_answers_the_identity_is_unverified():
    async with session(data=recorded_data(all_venues_down())) as client:
        payload = await call(client, "compare_price", query="ETH")
    assert payload["status"] == "no_reference"
    assert payload["comparisons"] == []
    assert payload["best"] is None
    assert any("no centralised reference price" in note.lower()
               for note in payload["notes"])
    assert set(payload["venue_failures"]) == set(helpers.VENUES)


# -- the depth ------------------------------------------------------------- #


async def test_pool_liquidity_reports_the_impact_at_four_sizes():
    async with session() as client:
        payload = await call(client, "pool_liquidity", query="ETH")
    assert payload["status"] == "resolved"
    assert payload["impact_sizes_usd"] == [1_000.0, 10_000.0, 100_000.0, 1_000_000.0]
    first = payload["pools"][0]
    assert set(first["impact"]) == {"1k", "10k", "100k", "1m"}
    for label in ("1k", "10k", "100k", "1m"):
        assert set(first["impact"][label]) == {"buy_bps", "sell_bps"}
    assert first["impact"]["1k"]["buy_bps"] <= first["impact"]["1m"]["buy_bps"]
    assert first["depth_usd"] == min(first["base_side_usd"], first["quote_side_usd"])


async def test_pool_liquidity_is_sorted_deepest_first_and_truncates():
    async with session() as client:
        full = await call(client, "pool_liquidity", query="ETH", limit=8)
        cut = await call(client, "pool_liquidity", query="ETH", limit=2)
    depths = [pool["depth_usd"] for pool in full["pools"]]
    assert depths == sorted(depths, reverse=True)
    assert cut["count"] == 2
    assert cut["truncated"] is True
    assert cut["pools"][0]["pair_address"] == full["pools"][0]["pair_address"]


# -- the scan -------------------------------------------------------------- #


async def test_the_default_scan_covers_the_watchlist_and_says_how_much_it_found():
    async with session() as client:
        payload = await call(client, "scan_spreads")
    scan = payload["scan"]
    assert payload["status"] == "scanned"
    assert scan["requested"] == len(pins.DEFAULT_SCAN)
    assert scan["rows"] >= scan["compared"]
    assert scan["compared"] <= scan["requested"]
    assert payload["notes"][0].startswith(str(scan["compared"]))
    assert "tickers" in payload["notes"][0]
    for row in payload["rows"]:
        assert {"symbol", "venue", "best_net_bps", "verdict", "flags"} <= set(row)


async def test_scan_rows_are_ranked_and_respect_the_limit():
    async with session() as client:
        payload = await call(client, "scan_spreads", limit=3)
    rows = payload["rows"]
    assert len(rows) <= 3
    assert payload["scan"]["truncated"] is True
    nets = [row["best_net_bps"] for row in rows]
    assert nets == sorted(nets, reverse=True)


async def test_scanning_two_tickers_asks_for_two():
    async with session() as client:
        payload = await call(client, "scan_spreads", symbols="PEPE, WIF")
    assert payload["scan"]["symbols"] == ["PEPE", "WIF"]
    assert payload["scan"]["requested"] == 2
    assert {row["symbol"] for row in payload["rows"]} <= {"PEPE", "WIF"}


async def test_a_list_of_tickers_is_accepted_too():
    async with session() as client:
        payload = await call(client, "scan_spreads", symbols=["pepe", "PEPE", "eth"])
    assert payload["scan"]["symbols"] == ["PEPE", "ETH"]


async def test_a_scan_longer_than_the_cap_is_shortened_with_a_note():
    many = [f"T{index:02d}" for index in range(pins.MAX_SCAN + 5)]
    async with session() as client:
        payload = await call(client, "scan_spreads", symbols=",".join(many), limit=1)
    assert payload["scan"]["requested"] == pins.MAX_SCAN
    assert any("at most" in note for note in payload["notes"])


async def test_an_empty_scan_is_a_caller_error():
    async with session() as client:
        payload = await call(client, "scan_spreads", symbols=" , ")
    assert payload["error"] == "no_symbols"


# -- the caller being wrong ------------------------------------------------ #


@pytest.mark.parametrize(
    "tool, arguments, code",
    [
        ("resolve_token", {"query": ""}, "empty_query"),
        ("resolve_token", {"query": "   "}, "empty_query"),
        ("resolve_token", {"query": "PEPE", "chain": "moon"}, "unknown_chain"),
        ("compare_price", {"query": "PEPE", "venue": "kraken"}, "unknown_venue"),
        ("compare_price", {"query": "PEPE", "size_usd": -5}, "invalid_size"),
        ("compare_price", {"query": "PEPE", "size_usd": 0}, "invalid_size"),
        ("compare_price", {"query": "PEPE", "dex_fee_bps": 5_000}, "invalid_fee"),
        ("compare_price", {"query": "PEPE", "cex_fee_bps": -1}, "invalid_fee"),
        ("compare_price", {"query": "PEPE", "size_usd": "big"}, "invalid_number"),
        ("pool_liquidity", {"query": "ETH", "limit": 0}, "invalid_limit"),
        ("pool_liquidity", {"query": "ETH", "limit": 99}, "invalid_limit"),
        ("scan_spreads", {"limit": 0}, "invalid_limit"),
        ("scan_spreads", {"symbols": " , "}, "no_symbols"),
    ],
)
async def test_a_bad_argument_is_our_own_error_not_an_sdk_exception(tool, arguments, code):
    async with session() as client:
        payload = await call(client, tool, **arguments)
    assert payload["error"] == code
    assert payload["message"]
    assert not payload["message"].startswith("Error executing tool")


async def test_a_wrongly_typed_argument_is_stopped_by_the_schema_with_its_name():
    """A non-string where the schema says string never reaches the tool body.

    That is the schema doing its job: the model is told the type up front, and
    the rejection names the argument. Our own validation covers the values a
    schema cannot describe, such as a size that is a number but not a usable one.
    """
    async with session() as client:
        payload = helpers.payload_of(
            await client.call_tool("resolve_token", {"query": 42})
        )
    assert payload["error"] == "invalid_arguments"
    assert "query" in payload["message"]


async def test_the_error_names_the_field_that_is_wrong():
    async with session() as client:
        payload = await call(client, "compare_price", query="PEPE", dex_fee_bps=9_999)
    assert payload["field"] == "dex_fee_bps"
    assert payload["message"]


async def test_an_unknown_chain_lists_the_ones_that_exist():
    async with session() as client:
        payload = await call(client, "resolve_token", query="PEPE", chain="moon")
    assert payload["error"] == "unknown_chain"
    assert "ethereum" in payload["message"]
    assert "solana" in payload["available"]


async def test_an_unknown_argument_is_ignored_rather_than_fatal():
    async with session() as client:
        payload = await call(client, "list_venues", probe=False, nonsense="x")
    assert payload["status"] == "ready"


# -- the languages --------------------------------------------------------- #


@pytest.mark.parametrize(
    "code, marker",
    [("es", "Identidad"), ("ru", "Идентичность")],
)
async def test_the_answer_speaks_the_locale_it_was_built_with(code, marker):
    async with session(code) as client:
        payload = await call(client, "compare_price", query="PEPE")
    assert any(marker in note for note in payload["notes"]), payload["notes"]


async def test_the_error_speaks_the_locale_as_well():
    async with session("ru") as client:
        payload = await call(client, "compare_price", query="PEPE", size_usd=-1)
    assert payload["error"] == "invalid_size"
    assert any(letter in payload["message"] for letter in "ыэюя")


async def test_every_tool_is_read_only_and_declares_it():
    async with session() as client:
        specs = await helpers.tool_specs(client)
    assert set(specs) == {"resolve_token", "compare_price", "scan_spreads",
                          "pool_liquidity", "list_venues"}
    for name, tool in specs.items():
        assert tool.annotations is not None, name
        assert tool.annotations.readOnlyHint is True, name
        assert tool.annotations.openWorldHint is True, name
        assert tool.description, name
        assert tool.title, name
        required = tool.inputSchema.get("required") or []
        assert required == [], f"{name} demands {required}"
