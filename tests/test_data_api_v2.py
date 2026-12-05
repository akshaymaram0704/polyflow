import httpx
import pytest

from app.clients.polymarket import LivePolymarketClient, data_api_aliases, normalize_position
from app.config import Settings


def test_v2_position_preserves_current_vs_lifetime_basis():
    raw = {
        "proxy_wallet": "w",
        "token_id": "t",
        "condition_id": "c",
        "current_size": 0,
        "total_size": 100,
        "avg_price": 0.4,
        "entry_cost_usdc": 0,
        "realized_pnl": 7,
        "unrealized_pnl": 0,
        "current_price": 0.8,
        "current_value": 0,
        "last_event_at": 1700000000,
    }
    position = normalize_position(raw)
    assert position["size"] == 0
    assert position["realized_pnl"] == 7
    assert position["proxy_wallet"] == "w"
    legacy = data_api_aliases(raw)
    assert legacy["totalBought"] * legacy["avgPrice"] == 40
    assert legacy["timestamp"] == 1700000000


@pytest.mark.asyncio
async def test_v2_cursor_does_not_stop_on_short_page_and_retains_filters():
    calls = []

    def respond(req):
        calls.append(req)
        assert req.url.path == "/v2/trades"
        assert "offset" not in req.url.params
        assert req.url.params["start"] == "100"
        assert req.url.params["user"] == "w"
        if len(calls) == 1:
            return httpx.Response(
                200,
                json={
                    "data": [{"token_id": "a"}],
                    "pagination": {"next_cursor": "next", "has_more": True},
                },
            )
        assert req.url.params["cursor"] == "next"
        return httpx.Response(
            200,
            json={
                "data": [{"token_id": "b"}],
                "pagination": {"next_cursor": None, "has_more": False},
            },
        )

    client = LivePolymarketClient(Settings())
    await client._client.aclose()
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    try:
        rows = await client.get_recent_trades("w", 100)
        assert [r["asset"] for r in rows] == ["a", "b"]
        assert len(calls) == 2
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["repeat", "incomplete", "cap"])
async def test_v2_refuses_incomplete_position_snapshot(case):
    client = LivePolymarketClient(Settings())

    async def get(url, params):
        if case == "incomplete":
            return {"data": [], "pagination": {"has_more": True, "next_cursor": None}}
        return {
            "data": [{"token_id": "x"}],
            "pagination": {"has_more": True, "next_cursor": "same"},
        }

    client._get = get
    try:
        with pytest.raises(ValueError):
            await client._pages("positions", "w", page=1, cap=1 if case == "cap" else 3)
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_closed_v2_history_is_explicitly_bounded():
    client = LivePolymarketClient(Settings(history_positions_limit=50))

    async def get(url, params):
        assert url.endswith("/v2/positions")
        assert params["status"] == "CLOSED"
        return {
            "data": [{"token_id": str(i), "condition_id": "c"} for i in range(50)],
            "pagination": {"has_more": True, "next_cursor": "more"},
        }

    client._get = get
    try:
        rows = await client.get_closed_positions("w")
        assert len(rows) == 50
        assert rows[0]["asset"] == "0"
    finally:
        await client.aclose()
