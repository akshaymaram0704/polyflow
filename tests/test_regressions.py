import asyncio
import time

import pytest

from app.cache.redis import MemoryCache
from app.clients.polymarket import normalize_market, normalize_trade
from app.clients.websocket import PriceStreamer


def test_numeric_strings_trade_and_dict_tag():
    trade = normalize_trade({"size": "100", "price": ".5"})
    assert trade["usd_value"] == 50
    assert normalize_market({"tags": [{"label": "Sports"}]})["category"] == "Sports"
    assert normalize_trade({"price": "NaN", "size": "Infinity"})["usd_value"] == 0


@pytest.mark.asyncio
async def test_memory_cache_expiry_and_bounded_queue():
    cache = MemoryCache()
    await cache.set("price", {"value": 1}, ttl=-1)
    assert await cache.get("price") is None
    assert await cache.get_many(["price"]) == {}
    queue = asyncio.Queue(maxsize=1)
    cache._subscribers["prices"] = {queue}
    await cache.publish("prices", "old")
    await cache.publish("prices", "new")
    assert queue.get_nowait() == "new"


@pytest.mark.asyncio
async def test_nested_price_changes():
    streamer = PriceStreamer()
    streamer._cache = MemoryCache()
    await streamer._handle_message(
        '{"event_type":"price_change","price_changes":[{"asset_id":"A","best_bid":"0.4","best_ask":"0.6"}]}'
    )
    value = await streamer._cache.get("price:A")
    assert value["price"] == 0.5 and value["ts"] <= time.time()


def test_same_transaction_distinct_fills_have_distinct_identity():
    from datetime import UTC, datetime

    from app.ingestion.trades import trade_identity

    trade = {
        "tx_hash": "tx",
        "wallet": "w",
        "asset": "a",
        "side": "BUY",
        "price": 0.5,
        "size": 1,
        "timestamp": datetime(2026, 1, 1, tzinfo=UTC),
    }
    assert trade_identity(trade) == trade_identity(dict(trade))
    assert trade_identity(trade) != trade_identity({**trade, "size": 2})
    assert trade_identity(trade) != trade_identity({**trade, "side": "SELL"})
    assert trade_identity({**trade, "timestamp": None}) is None


async def test_official_sports_discovery_requires_tag_membership(monkeypatch):
    from app.clients.polymarket import LivePolymarketClient
    from app.config import settings

    client = LivePolymarketClient(settings)

    async def fake(url, params=None):
        if url.endswith("/tags/slug/sports"):
            return {"id": "1", "slug": "sports"}
        return [
            dict(
                tags=[{"id": "1", "slug": "sports", "label": "Sports"}],
                markets=[
                    {
                        "conditionId": "s",
                        "question": "Team A versus B",
                        "active": True,
                        "closed": False,
                    },
                    {"conditionId": "closed", "closed": True},
                ],
            ),
            dict(
                tags=[{"id": "2", "slug": "politics"}],
                markets=[{"conditionId": "p", "question": "Win an election"}],
            ),
        ]

    monkeypatch.setattr(client, "_get", fake)
    result = await client.get_sports_markets()
    assert [r["condition_id"] for r in result] == ["s"]
    assert result[0]["category"] == "Sports"
    await client._client.aclose()


async def test_market_refresh_preserves_known_category(monkeypatch):
    from app.config import settings
    from app.db.models import Market
    from app.db.session import SessionLocal
    from app.ingestion import markets

    monkeypatch.setattr(settings, "category", "")

    class Client:
        async def get_markets(self, **kwargs):
            return [dict(condition_id="category-preserve", question="Sports test", category=None)]

    monkeypatch.setattr(markets, "get_client", lambda: Client())
    async with SessionLocal() as session:
        session.add(
            Market(condition_id="category-preserve", question="Sports test", category="Sports")
        )
        await session.commit()
        await markets.sync_markets(session)
        assert (await session.get(Market, "category-preserve")).category == "Sports"
