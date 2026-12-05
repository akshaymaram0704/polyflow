"""Sports discovery displays verifiable quotes, not synthetic picks or stale actions."""

from datetime import timedelta

import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.alpha import MarketDefinition, MarketSample
from app.db.base import Base, utcnow
from app.db.evidence import DataState
from app.db.models import Market


@pytest_asyncio.fixture
async def board_db(tmp_path, monkeypatch):
    from app.db.session import get_session
    from app.main import app

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/board.db")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)

    async def override():
        async with factory() as s:
            yield s

    monkeypatch.setitem(app.dependency_overrides, get_session, override)
    yield factory
    await engine.dispose()


async def seed(factory):
    now = utcnow()
    async with factory() as s:
        for asset, category, ask, age, rest in [
            ("fair", "Sports", 0.5, 0, True),
            ("favorite", "Sports", 0.98, 0, True),
            ("stale", "Sports", 0.4, 60, False),
            ("politics", "Politics", 0.5, 0, True),
        ]:
            s.add(
                Market(
                    condition_id=asset,
                    question=asset + " match",
                    category=category,
                    outcomes=["Yes"],
                    clob_token_ids=[asset],
                    active=True,
                    closed=False,
                )
            )
            source = now - timedelta(seconds=age if not rest else 100)
            book = dict(timestamp=str(source.timestamp() * 1000))
            if rest:
                book.update(verification_source="official_clob_rest", verified_at=now.isoformat())
            s.add(
                MarketSample(
                    id=asset,
                    asset=asset,
                    market=asset,
                    outcome="Yes",
                    category=category,
                    source_at=source,
                    received_at=now,
                    persisted_at=now,
                    connection="test",
                    bid=ask - 0.01,
                    ask=ask,
                    midpoint=ask - 0.005,
                    book=book,
                    features={
                        "source": "polymarket_official_rest"
                        if rest
                        else "polymarket_market_websocket"
                    },
                )
            )
        s.add(
            MarketDefinition(
                market="fair", observed_at=now, proof={"fee": {"fd": {"r": 0.05, "e": 1}}}
            )
        )
        s.add(DataState(key="sports_market_links", value={"links": {"fair": "observed-event"}}))
        await s.commit()


async def test_default_price_band_and_staleness_are_honest(client, board_db):
    await seed(board_db)
    r = await client.get("/product/alpha/markets")
    assert r.status_code == 200
    data = r.json()
    items = {i["asset"]: i for i in data["items"]}
    assert set(items) == {"fair", "stale"}
    assert items["fair"]["fresh"] and not items["stale"]["fresh"]
    assert items["fair"]["breakeven_probability"] == 0.5125
    assert items["fair"]["model_probability"] is None and not items["fair"]["recommendation"]
    assert items["fair"]["polymarket_url"] == "https://polymarket.com/event/observed-event"
    assert data["recommendations"] == [] and data["live_execution_available"] is False
    assert (await client.get("/product/alpha/markets?search=FAIR")).json()["total"] == 1
    assert (await client.get("/product/alpha/markets?min_price=.7&max_price=.4")).status_code == 422
    assert (await client.get("/product/alpha/markets?max_price=.98")).status_code == 422


async def test_empty_product_does_not_claim_readiness(client, board_db):
    r = (await client.get("/health/product")).json()
    assert r["paper_workflow"] == "WAITING"
    assert not r["public_multiuser_release_ready"]
    assert r["wallet_execution"] == "NOT IMPLEMENTED"


async def test_production_memory_fallback_is_not_healthy(client, board_db, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "env", "production")
    r = await client.get("/health/ready")
    assert r.status_code == 503 and r.json()["cache"] is False
