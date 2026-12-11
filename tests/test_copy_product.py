"""Production-product journeys and financial invariants in an isolated database."""

from datetime import timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.copying.service import detect, execute_signal
from app.copying.simulator import FeeSchedule
from app.db.base import Base, utcnow
from app.db.evidence import (
    Follower,
    RealizedObservation,
    SkillSnapshot,
)
from app.db.models import Market, Trader
from app.db.product import ObservedQuote, TrackedTrader, TraderAllocation
from app.services.portfolio import portfolio_view

WALLET = "0x" + "ab" * 20


@pytest_asyncio.fixture
async def product(tmp_path, monkeypatch):
    from app.db.session import get_session
    from app.main import create_app

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/product.db")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(settings, "copy_enabled", True)
    monkeypatch.setattr(settings, "use_fixtures", False)
    monkeypatch.setattr(settings, "operator_token", "product-test-token")
    application = create_app()

    async def session_dependency():
        async with factory() as session:
            yield session

    application.dependency_overrides[get_session] = session_dependency
    now = utcnow()
    async with factory() as session:
        session.add(Trader(proxy_wallet=WALLET))
        session.add(TrackedTrader(wallet=WALLET, history_at=now, detail={}, status="WATCH"))
        session.add(
            SkillSnapshot(
                wallet=WALLET,
                as_of=now,
                model_version="realized-nig-v1-unvalidated",
                eligible=True,
                score=60,
                evidence={
                    "eligible": True,
                    "markets": 50,
                    "active_days": 35,
                    "roi": 0.1,
                    "confidence_weight": 0.9,
                    "span_days": 90,
                },
            )
        )
        session.add(
            Market(
                condition_id="market",
                question="magic vs FaZe",
                active=True,
                closed=False,
                outcomes=["magic", "FaZe"],
                clob_token_ids=["other", "asset"],
                category="Sports",
            )
        )
        await session.commit()
    async with AsyncClient(
        transport=ASGITransport(app=application),
        base_url="http://test",
        headers={"Authorization": "Bearer product-test-token"},
    ) as client:
        yield client, factory, monkeypatch
    await engine.dispose()


async def subscribe(client):
    r = await client.post("/product/setup", json={"capital": 1000})
    assert r.status_code == 200, r.text
    r = await client.put(
        f"/product/allocations/{WALLET}",
        json={
            "capital": 100,
            "policy": {
                "paused": False,
                "require_positive_edge": False,
                "min_skill": 0,
                "min_copyability": 0,
                "processing_delay_seconds": 0,
                "slippage_buffer_bps": 0,
            },
        },
    )
    assert r.status_code == 200, r.text


def quote(now, bid=0.49, ask=0.50, depth=10000):
    return {
        "asset_id": "asset",
        "market": "market",
        "timestamp": str(int(now.timestamp() * 1000)),
        "hash": uuid4().hex,
        "min_order_size": "1",
        "bids": [{"price": str(bid), "size": str(depth)}],
        "asks": [{"price": str(ask), "size": str(depth)}],
        "accepting_orders": True,
    }


async def event(factory, *, side="BUY", price=0.5, outcome="FaZe", age=5):
    now = utcnow()
    async with factory() as session:
        f = await session.get(Follower, "primary-paper")
        f.created_at = now - timedelta(hours=1)
        allocation = (await session.execute(select(TraderAllocation))).scalar_one()
        allocation.started_at = now - timedelta(minutes=10)
        await session.commit()
        trade = {
            "wallet": WALLET,
            "asset": "asset",
            "condition_id": "market",
            "tx_hash": uuid4().hex,
            "timestamp": now - timedelta(seconds=age),
            "side": side,
            "price": price,
            "size": 100,
            "outcome": outcome,
            "title": "magic vs FaZe",
        }
        key = await detect(session, f, trade)
        await session.commit()
    return key, utcnow(), trade


@pytest.mark.asyncio
async def test_discover_detail_copy_fill_portfolio_activity_exit(product):
    client, factory, _ = product
    board = (await client.get("/product/discover")).json()
    assert board["items"][0]["wallet"] == WALLET
    assert board["items"][0]["expected_copy_return"] is None
    detail = (await client.get("/product/traders/" + WALLET)).json()
    assert detail["wallet"] == WALLET and detail["simulation"]["return"] is None
    await subscribe(client)
    initial = (await client.get("/product/portfolio")).json()
    assert initial["cash"] == initial["equity"] == 1000 and initial["allocated_capital"] == 100
    key, now, trade = await event(factory)
    b = quote(now)
    async with factory() as session:
        result = await execute_signal(session, key, book=b, fee=FeeSchedule(0.02), now=now)
        assert result["state"] == "FILLED", result
    async with factory() as session:
        session.add(
            ObservedQuote(
                asset="asset",
                condition_id="market",
                quote_at=now,
                book=b,
                bid=0.49,
                ask=0.5,
                fee={"rate": 0.02},
            )
        )
        await session.commit()
    p = (await client.get("/product/portfolio")).json()
    assert p["reconciled"] and abs(p["ledger_error"]) < 1e-8
    assert p["equity"] < 1000 and p["positions"][0]["outcome"] == "FaZe"
    assert p["unrealized_pnl"] < 0
    a = (await client.get("/product/activity")).json()["items"][0]
    assert a["outcome"] == "FaZe" and a["fill"]["price"] == 0.5
    assert [t["state"] for t in a["transitions"]][-1] == "FILLED"
    async with factory() as session:
        f = await session.get(Follower, "primary-paper")
        assert await detect(session, f, trade) == key
        await session.commit()
    async with factory() as session:
        assert (await execute_signal(session, key, book=b, fee=FeeSchedule(0.02), now=now))[
            "duplicate"
        ]
    sell, now, _ = await event(factory, side="SELL", price=0.60)
    async with factory() as session:
        r = await execute_signal(
            session, sell, book=quote(now, bid=0.60, ask=0.61), fee=FeeSchedule(0.02), now=now
        )
        assert r["state"] == "FILLED", r
    p = (await client.get("/product/portfolio")).json()
    assert p["open_positions"] == 0 and p["realized_pnl"] > 0 and p["equity"] == p["cash"]
    assert p["reconciled"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change,reason",
    [
        ("move", "price moved too far"),
        ("stale_quote", "stale quote"),
        ("stale_signal", "stale leader"),
        ("thin", "insufficient copy capacity"),
        ("edge", "remaining net edge"),
        ("pause", "paused"),
    ],
)
async def test_copy_skip_reasons(product, change, reason):
    client, factory, _ = product
    await subscribe(client)
    key, now, _ = await event(factory, age=120 if change == "stale_signal" else 5)
    b = quote(now, ask=0.55 if change == "move" else 0.50, depth=1 if change == "thin" else 10000)
    if change == "stale_quote":
        b["timestamp"] = str(int((now - timedelta(seconds=40)).timestamp() * 1000))
    if change in ("edge", "pause"):
        async with factory() as session:
            a = (await session.execute(select(TraderAllocation))).scalar_one()
            if change == "edge":
                a.policy = {**a.policy, "require_positive_edge": True}
            else:
                a.status = "PAUSED"
            await session.commit()
    async with factory() as session:
        r = await execute_signal(session, key, book=b, fee=FeeSchedule(0), now=now)
        assert reason in r["reason"], r
    p = (await client.get("/product/portfolio")).json()
    assert p["cash"] == 1000 and p["open_positions"] == 0


@pytest.mark.asyncio
async def test_allocation_does_not_debit_cash_and_cannot_reset_or_overallocate(product):
    client, _, _ = product
    await subscribe(client)
    assert (await client.post("/product/setup", json={"capital": 999999})).status_code == 409
    assert (
        await client.put("/product/allocations/" + WALLET, json={"capital": 1001})
    ).status_code == 409
    for action in ["pause", "resume", "stop"]:
        r = await client.post(f"/product/allocations/{WALLET}/control", json={"action": action})
        assert r.status_code == 200
        assert (await client.get("/product/portfolio")).json()["cash"] == 1000
    assert (
        await client.post(f"/product/allocations/{WALLET}/control", json={"action": "resume"})
    ).status_code == 409


@pytest.mark.asyncio
async def test_local_auth_never_allows_cross_site_or_remote_access(product):
    client, _, _ = product
    assert (
        await client.post("/product/setup", json={"capital": 1000}, headers={"Authorization": ""})
    ).status_code == 401
    assert (
        await client.post(
            "/product/setup",
            json={"capital": 1000},
            headers={"Authorization": "", "Host": "evil.example", "Origin": "https://evil.example"},
        )
    ).status_code == 401


@pytest.mark.asyncio
async def test_stale_mark_never_becomes_fake_equity(product):
    client, factory, _ = product
    await subscribe(client)
    key, now, _ = await event(factory)
    async with factory() as session:
        await execute_signal(session, key, book=quote(now), fee=FeeSchedule(0), now=now)
    async with factory() as session:
        p = await portfolio_view(session, "primary-paper", now=now + timedelta(seconds=60))
        assert p["equity"] is None and p["total_pnl"] is None
        assert p["reconciled"] and p["cash"] > 0


@pytest.mark.asyncio
async def test_manual_approval_still_requires_new_quote(product):
    client, factory, _ = product
    await subscribe(client)
    async with factory() as session:
        a = (await session.execute(select(TraderAllocation))).scalar_one()
        a.policy = {**a.policy, "auto_execute": False}
        await session.commit()
    key, now, _ = await event(factory)
    async with factory() as session:
        r = await execute_signal(session, key, book=quote(now), fee=FeeSchedule(0), now=now)
        assert r["state"] == "DETECTED"
    assert (await client.post("/product/activity/" + key + "/approve")).status_code == 200
    async with factory() as session:
        r = await execute_signal(
            session, key, book=quote(now, ask=0.59), fee=FeeSchedule(0), now=now
        )
        assert r["state"] == "SKIPPED" and "price moved" in r["reason"]


@pytest.mark.asyncio
async def test_production_has_no_legacy_signal_or_execution_routes(product):
    client, _, _ = product
    for path in ["/recommendations", "/backtest", "/trading/orders"]:
        assert (await client.get(path)).status_code == 404


@pytest.mark.asyncio
async def test_history_sync_is_immediate_incremental_and_reports_failure(product):
    _, factory, monkeypatch = product
    from app.ingestion import history
    from app.services import health

    monkeypatch.setattr(health, "SessionLocal", factory)
    now = utcnow()

    class Client:
        async def get_closed_positions(self, wallet):
            return [
                {
                    "timestamp": int((now - timedelta(days=i * 2)).timestamp()),
                    "asset": f"t{i}",
                    "conditionId": f"m{i}",
                    "avgPrice": 0.5,
                    "totalBought": 100,
                    "realizedPnl": 10,
                }
                for i in range(30)
            ]

    monkeypatch.setattr(history, "get_client", lambda: Client())
    async with factory() as session:
        assert await history.sync_history(session, [WALLET]) == 30
    async with factory() as session:
        assert await history.sync_history(session, [WALLET]) == 0
        assert (
            await session.execute(select(func.count()).select_from(RealizedObservation))
        ).scalar() == 30
        track = await session.get(TrackedTrader, WALLET)
        assert track.history_at and track.status == "WATCH"

    class Broken:
        async def get_closed_positions(self, wallet):
            raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(history, "get_client", lambda: Broken())
    async with factory() as session:
        await history.sync_history(session, [WALLET])
        track = await session.get(TrackedTrader, WALLET)
        assert track.status == "API ERROR" and track.history_at is not None
        assert "upstream unavailable" in track.detail["history_error"]


@pytest.mark.asyncio
async def test_stopped_inventory_reserves_capital_and_cannot_bypass_reconfigure(product):
    client, factory, _ = product
    await subscribe(client)
    key, now, _ = await event(factory)
    async with factory() as session:
        assert (await execute_signal(session, key, book=quote(now), fee=FeeSchedule(0), now=now))[
            "state"
        ] == "FILLED"
    assert (
        await client.put(f"/product/allocations/{WALLET}", json={"capital": 1})
    ).status_code == 409
    assert (
        await client.post(f"/product/allocations/{WALLET}/control", json={"action": "stop"})
    ).status_code == 200
    for action in ("pause", "resume"):
        assert (
            await client.post(f"/product/allocations/{WALLET}/control", json={"action": action})
        ).status_code == 409
    second = "0x" + "cd" * 20
    async with factory() as session:
        session.add(Trader(proxy_wallet=second))
        await session.commit()
    assert (
        await client.put(f"/product/allocations/{second}", json={"capital": 1000})
    ).status_code == 409
    p = (await client.get("/product/portfolio")).json()
    assert p["allocated_capital"] == 0 and p["reserved_capital"] > 0
    assert p["unallocated_capital"] < 1000
    assert (
        await client.put("/product/allocations/invalid", json={"capital": 100})
    ).status_code == 422


@pytest.mark.asyncio
async def test_global_risk_overrides_looser_allocation(product):
    client, factory, _ = product
    await subscribe(client)
    response = await client.put("/product/risk", json={"max_trade_usd": 2})
    assert response.status_code == 200
    key, now, _ = await event(factory)
    async with factory() as session:
        result = await execute_signal(session, key, book=quote(now), fee=FeeSchedule(0), now=now)
        assert result["state"] == "FILLED"
    activity = (await client.get("/product/activity")).json()["items"][0]
    assert activity["fill"]["notional"] <= 2.000001
    assert (await client.get("/copy/followers")).status_code == 404


@pytest.mark.asyncio
async def test_startup_immediately_runs_history_without_blocking_http(monkeypatch):
    import asyncio

    from fastapi import FastAPI

    from app.main import _start_in_process_worker
    from app.worker import pipeline, scheduler

    started, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def history():
        calls.append("history")
        started.set()
        await release.wait()

    async def other():
        calls.append("other")

    class Scheduler:
        def start(self):
            calls.append("scheduler")

    monkeypatch.setattr(scheduler, "build_scheduler", Scheduler)
    monkeypatch.setattr(pipeline, "job_history", history)
    for name in ("job_sync_markets", "job_sync_trades", "job_sync_traders", "job_scoring"):
        monkeypatch.setattr(pipeline, name, other)
    tasks = await asyncio.wait_for(_start_in_process_worker(asyncio.Event(), FastAPI()), 1)
    await asyncio.wait_for(started.wait(), 1)
    assert calls == ["scheduler", "history"]
    release.set()
    await asyncio.gather(*tasks)
    assert calls.count("history") == 2


@pytest.mark.asyncio
async def test_poll_quote_decision_and_duplicate_cycle_use_same_ledger(product):
    client, factory, monkeypatch = product
    from app.clients import polymarket
    from app.copying import service, worker
    from app.db import session as database
    from app.db.product import LeaderEvent
    from app.services import health

    await subscribe(client)
    now = utcnow()
    async with factory() as session:
        f = await session.get(Follower, "primary-paper")
        f.created_at = now - timedelta(hours=1)
        a = (await session.execute(select(TraderAllocation))).scalar_one()
        a.started_at = now - timedelta(hours=1)
        await session.commit()
    trade = {
        "wallet": WALLET,
        "asset": "asset",
        "condition_id": "market",
        "tx_hash": "0x123",
        "timestamp": now - timedelta(seconds=1),
        "side": "BUY",
        "price": 0.5,
        "size": 100,
        "title": "magic vs FaZe",
        "outcome": "FaZe",
    }
    calls = []

    class PublicData:
        async def get_recent_trades(self, wallet, since):
            assert wallet == WALLET
            return [trade]

        async def get_market(self, market):
            calls.append("metadata")
            return {
                "condition_id": market,
                "question": "magic vs FaZe",
                "active": True,
                "closed": False,
                "outcomes": ["FaZe"],
                "clob_token_ids": ["asset"],
                "category": "Sports",
            }

        async def get_fee_info(self, market):
            calls.append("fee")
            return {"fd": {"r": 0, "e": 1}, "ao": True}

        async def get_book(self, asset):
            calls.append("book")
            return quote(utcnow())

    mock = PublicData()
    for module in (worker, database, health):
        monkeypatch.setattr(module, "SessionLocal", factory)
    monkeypatch.setattr(worker, "get_client", lambda: mock)
    monkeypatch.setattr(polymarket, "get_client", lambda: mock)
    monkeypatch.setattr(service, "get_client", lambda: mock)
    monkeypatch.setattr(settings, "tracked_research_wallets", 0)
    first = await worker.poll_copy_signals()
    assert first["events"] == 1 and first["processed"] == 1
    assert calls[-3:] == ["metadata", "fee", "book"]
    second = await worker.poll_copy_signals()
    assert second["events"] == second["processed"] == 0
    async with factory() as session:
        assert (await session.execute(select(func.count()).select_from(LeaderEvent))).scalar() == 1
    activity = (await client.get("/product/activity")).json()
    assert activity["total"] == 1 and activity["items"][0]["state"] == "FILLED"
    assert activity["items"][0]["outcome"] == "FaZe"
    assert (await client.get("/product/portfolio")).json()["reconciled"]


@pytest.mark.asyncio
async def test_missing_score_gets_research_haircut_not_full_confidence(product):
    from sqlalchemy import delete

    client, factory, _ = product
    await subscribe(client)
    async with factory() as session:
        await session.execute(delete(SkillSnapshot))
        await session.commit()
    key, now, _ = await event(factory)
    async with factory() as session:
        result = await execute_signal(session, key, book=quote(now), fee=FeeSchedule(0), now=now)
        assert result["state"] == "FILLED"
    activity = (await client.get("/product/activity")).json()["items"][0]
    assert activity["decision"]["sizing_evidence_weight"] == 0.1
    assert activity["fill"]["notional"] <= 1.000001


async def test_first_account_initializes_control_but_preserves_emergency_stop(product):
    from app.db.evidence import DataState

    client, factory, monkeypatch = product
    assert (await client.get("/product/status")).json()["global_paused"]
    assert (await client.post("/product/setup", json={"capital": 1000})).status_code == 200
    assert not (await client.get("/product/status")).json()["global_paused"]
    assert (await client.post("/product/control", json={"paused": True})).status_code == 200
    assert (await client.post("/product/setup", json={"capital": 2000})).status_code == 409
    async with factory() as s:
        assert (await s.get(DataState, "copy_control")).value["paused"] is True
        assert (await s.get(Follower, "primary-paper")).cash == 1000


async def test_production_never_trusts_localhost_without_operator_token(product):
    from fastapi import HTTPException
    from starlette.requests import Request

    from app.api.routes.product import access

    _, _, monkeypatch = product
    monkeypatch.setattr(settings, "env", "production")
    monkeypatch.setattr(settings, "local_paper_access", True)
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "http",
            "path": "/",
            "query_string": b"",
            "headers": [(b"host", b"127.0.0.1")],
            "client": ("127.0.0.1", 9999),
            "server": ("127.0.0.1", 8000),
        }
    )
    with pytest.raises(HTTPException) as denied:
        await access(request)
    assert denied.value.status_code == 401


@pytest.mark.parametrize("paused", [True, False])
async def test_initial_setup_preserves_preexisting_global_control(product, paused):
    from app.db.evidence import DataState

    client, factory, _ = product
    async with factory() as s:
        s.add(DataState(key="copy_control", value={"paused": paused}))
        await s.commit()
    assert (await client.post("/product/setup", json={"capital": 1000})).status_code == 200
    assert (await client.get("/product/status")).json()["global_paused"] == paused
