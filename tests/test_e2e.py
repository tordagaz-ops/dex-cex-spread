"""Layer 3: the real process, the real protocol, no network.

Every test here starts ``python -m mcp_dex_cex_spread.server`` and speaks
JSON-RPC to it over stdin and stdout. Only paths that cannot reach a venue are
used, so the suite stays offline: the handshake, the tool list, the annotations
on the wire, the schema, and the validation that runs before the first fetch.
Live calls are in ``test_live.py``.
"""

from __future__ import annotations

import json

import pytest

from mcp_dex_cex_spread.i18n import MESSAGES

from .mcp_stdio import MODULE, PROTOCOL_VERSION, StdioServer

pytestmark = pytest.mark.e2e

TOOL_NAMES = ["compare_price", "list_venues", "pool_liquidity", "resolve_token",
              "scan_spreads"]


@pytest.fixture()
def server():
    with StdioServer() as instance:
        instance.initialize()
        yield instance


def text_of(answer: dict) -> str:
    return answer["result"]["content"][0]["text"]


def test_the_process_starts_and_handshakes(server):
    answer = server.initialize()
    result = answer["result"]
    assert result["protocolVersion"] == PROTOCOL_VERSION
    assert result["serverInfo"]["name"] == "dex-cex-spread"
    assert "tools" in result["capabilities"]


def test_the_entry_point_is_the_documented_module(server):
    assert MODULE == "mcp_dex_cex_spread.server"


def test_the_server_publishes_five_tools(server):
    tools = server.list_tools()
    assert sorted(tool["name"] for tool in tools) == TOOL_NAMES


def test_tools_carry_read_only_annotations_on_the_wire(server):
    for tool in server.list_tools():
        annotations = tool["annotations"]
        assert annotations["readOnlyHint"] is True, tool["name"]
        assert annotations["openWorldHint"] is True, tool["name"]
        assert tool["title"], tool["name"]
        assert len(tool["description"]) > 80, tool["name"]


def test_every_parameter_has_a_description(server):
    for tool in server.list_tools():
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        assert schema.get("properties"), tool["name"]
        for name, parameter in schema["properties"].items():
            variants = [parameter] + (parameter.get("anyOf") or [])
            description = next(
                (item.get("description") for item in variants if item.get("description")),
                None,
            )
            assert description, f"{tool['name']}.{name}"
            assert len(description) > 20, f"{tool['name']}.{name}"


def test_no_tool_declares_required_arguments(server):
    # Every argument has a defensible default, and the defaults describe the
    # product: the whole watchlist, ten thousand dollars, a 30 bps pool fee.
    for tool in server.list_tools():
        assert tool["inputSchema"].get("required", []) == [], tool["name"]


def test_list_venues_answers_over_the_wire_without_network(server):
    content = server.call("list_venues", {"probe": False})["result"]["content"]
    assert content[0]["type"] == "text"
    payload = json.loads(content[0]["text"])
    assert payload["status"] == "ready"
    assert [row["name"] for row in payload["venues"]] == ["bybit", "okx", "binance"]
    assert all("probe" not in row for row in payload["venues"])
    assert len(payload["pins"]) == 6


def test_a_rejected_argument_is_json_not_a_crash(server):
    payload = json.loads(
        text_of(server.call("compare_price", {"query": "PEPE", "venue": "kraken"}))
    )
    assert payload["error"] == "unknown_venue"
    assert payload["message"]
    assert payload["available"] == ["bybit", "okx", "binance"]


def test_an_unknown_argument_is_ignored_by_the_sdk(server):
    # FastMCP drops arguments a tool does not declare instead of failing the call,
    # so a client with a stale field still gets an answer. Documented here because
    # it is the difference between "my validation is wrong" and "the SDK never saw
    # the argument".
    payload = json.loads(
        text_of(server.call("list_venues", {"probe": False, "colour": "red"}))
    )
    assert payload["status"] == "ready"


def test_an_empty_query_is_reported_before_any_fetch(server):
    payload = json.loads(text_of(server.call("resolve_token", {"query": "  "})))
    assert payload["error"] == "empty_query"
    assert payload["message"]


def test_an_unknown_chain_lists_the_supported_ones(server):
    payload = json.loads(text_of(server.call("resolve_token", {"query": "PEPE",
                                                               "chain": "moon"})))
    assert payload["error"] == "unknown_chain"
    assert "ethereum" in payload["available"]
    assert "solana" in payload["available"]


def test_a_negative_size_is_reported_before_any_fetch(server):
    payload = json.loads(
        text_of(server.call("compare_price", {"query": "PEPE", "size_usd": -1}))
    )
    assert payload["error"] == "invalid_size"


def test_a_bad_limit_reports_the_english_message(server):
    payload = json.loads(text_of(server.call("pool_liquidity", {"query": "ETH",
                                                                "limit": 900})))
    assert payload["error"] == "invalid_limit"
    assert "between" in payload["message"]


def test_an_empty_watchlist_is_reported_before_any_fetch(server):
    payload = json.loads(text_of(server.call("scan_spreads", {"symbols": " , "})))
    assert payload["error"] == "no_symbols"


def test_russian_locale_is_applied_from_the_environment():
    with StdioServer(env={"MCP_LOCALE": "ru"}) as server:
        server.initialize()
        tools = {tool["name"]: tool for tool in server.list_tools()}
        assert tools["compare_price"]["title"] == MESSAGES["ru"]["tool.compare_price.title"]
        assert tools["compare_price"]["title"] != MESSAGES["en"]["tool.compare_price.title"]
        payload = json.loads(text_of(server.call("list_venues", {"probe": False})))
        assert any("Идентичность" in note for note in payload["notes"])


def test_spanish_locale_is_applied_from_the_environment():
    with StdioServer(env={"MCP_LOCALE": "es"}) as server:
        server.initialize()
        payload = json.loads(
            text_of(server.call("compare_price", {"query": "PEPE", "size_usd": 0}))
        )
        assert payload["error"] == "invalid_size"
        assert "positiva" in payload["message"]


def test_the_server_announces_its_instructions(server):
    answer = server.initialize()
    instructions = answer["result"].get("instructions")
    assert instructions is None or len(instructions) > 100


def test_an_unknown_tool_is_an_error_not_a_hang(server):
    answer = server.call("no_such_tool", {})
    assert "error" in answer or answer["result"].get("isError") is True


def test_garbage_on_stdin_does_not_kill_the_server(server):
    server.send_line("this is not json")
    payload = json.loads(text_of(server.call("list_venues", {"probe": False})))
    assert payload["status"] == "ready"


def test_the_process_survives_a_burst_of_bad_calls(server):
    for _ in range(5):
        server.call("resolve_token", {"chain": "nowhere"})
    payload = json.loads(text_of(server.call("list_venues", {"probe": False})))
    assert payload["status"] == "ready"
