from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select

from app.config import settings
from app.copying.risk import CopyPolicy, size_budget
from app.copying.service import detect, execute_signal, transition
from app.copying.simulator import FeeSchedule, copyability, simulate_fill
from app.db.evidence import CopyFill, CopySignal, DataState, Follower, MarketResolution
from app.db.models import Market
from app.db.session import SessionLocal

WALLET = "0x" + "a" * 40
NOW = datetime.now(UTC)


def book(now=NOW, **extra):
    return {
        "asset_id": "test-asset",
        "market": "test-market",
        "timestamp": str(int(now.timestamp() * 1000)),
        "bids": [{"price": ".49", "size": "1000"}],
        "asks": [{"price": ".50", "size": "1000"}],
        "min_order_size": "1",
        **extra,
    }


def fill(**kwargs):
    args = dict(
        book=book(),
        side="BUY",
        budget=10,
        shares_limit=100,
        limit_price=0.52,
        fee=FeeSchedule(0.02),
        execution_at=NOW,
        max_age=10,
        participation=0.1,
    )
    args.update(kwargs)
    return simulate_fill(**args)


def test_fee_inclusive_budget_and_finite_depth():
    result = fill()
    assert result.fees > 0
    assert result.notional + result.fees <= 10
    assert result.shares < 20
    result = fill(budget=1000)
    assert result.shares <= 100


@pytest.mark.parametrize(
    "quote", [book(NOW - timedelta(seconds=11)), book(NOW + timedelta(seconds=1))]
)
def test_no_stale_or_future_quotes(quote):
    assert fill(book=quote).shares == 0


@pytest.mark.parametrize(
    "quote",
    [
        book(asks=[]),
        book(asks=[{"price": "NaN", "size": "20"}]),
        book(bids=[{"price": ".6", "size": "20"}]),
    ],
)
def test_no_bad_or_crossed_book(quote):
    assert fill(book=quote).shares == 0


def test_price_move_and_minimum_order_rejected():
    assert fill(limit_price=0.48).shares == 0
    assert fill(book=book(min_order_size="1000")).shares == 0


def test_no_short_selling():
    assert fill(side="SELL", shares_limit=0).shares == 0
    result = fill(side="SELL", shares_limit=5, limit_price=0.48)
    assert result.shares == 5


def test_cross_leader_market_and_category_limits():
    policy = CopyPolicy()
    common = dict(
        cash=1000, equity=1000, wallet=WALLET, market="X", category="sports", confidence=1
    )
    lots = [{"wallet": "other", "condition_id": "X", "category": "sports", "cost": 50}]
    assert size_budget(policy, positions=lots, **common) == 0
    lots[0].update(condition_id="Y", cost=200)
    assert size_budget(policy, positions=lots, **common) == 0


def test_copyability_requires_attempts_and_uses_lower_bound():
    assert copyability([{"fill_fraction": 1}] * 19)["score"] is None
    assert 80 < copyability([{"fill_fraction": 1}] * 20)["score"] < 100
    assert copyability([{"fill_fraction": 0}] * 20)["score"] == pytest.approx(0)


async def seed(monkeypatch, **overrides):
    monkeypatch.setattr(settings, "copy_enabled", True)
    policy = CopyPolicy(
        leaders=[WALLET],
        paused=False,
        min_skill=0,
        min_copyability=0,
        require_positive_edge=False,
        processing_delay_seconds=0,
        slippage_buffer_bps=0,
        # No score: 10% requested risk times 0.1 research haircut = $10 test budget.
        trade_fraction=0.1,
        **overrides,
    )
    follower = Follower(
        id=uuid4().hex,
        initial_cash=1000,
        cash=1000,
        policy=policy.model_dump(),
        created_at=NOW - timedelta(hours=1),
    )
    trade = dict(
        wallet=WALLET,
        asset="test-asset",
        condition_id="test-market",
        tx_hash=uuid4().hex,
        timestamp=NOW - timedelta(seconds=5),
        side="BUY",
        price=0.5,
        size=100,
    )
    async with SessionLocal() as session:
        await session.execute(
            delete(DataState).where(DataState.value["kind"].as_string() == "book_usage")
        )
        await session.merge(
            Market(
                condition_id="test-market",
                question="Test only",
                active=True,
                closed=False,
                category="sports",
            )
        )
        session.add(follower)
        await session.commit()
        key = await detect(session, follower, trade)
        signal = await session.get(CopySignal, key)
        signal.detected_at = NOW - timedelta(seconds=1)
        await session.commit()
    return follower, trade, key


@pytest.mark.asyncio
async def test_detection_dedupe_and_atomic_fill(monkeypatch):
    follower, trade, key = await seed(monkeypatch)
    async with SessionLocal() as session:
        assert await detect(session, follower, trade) == key
        await session.commit()
    async with SessionLocal() as session:
        result = await execute_signal(session, key, book=book(), fee=FeeSchedule(0.02), now=NOW)
        assert result["state"] == "FILLED"
    async with SessionLocal() as session:
        repeat = await execute_signal(session, key, book=book(), fee=FeeSchedule(0.02), now=NOW)
        assert repeat["duplicate"]
    async with SessionLocal() as session:
        count = (
            await session.execute(
                select(func.count()).select_from(CopyFill).where(CopyFill.signal_id == key)
            )
        ).scalar_one()
        assert count == 1
        account = await session.get(Follower, follower.id)
        assert 990 <= account.cash < 991


@pytest.mark.asyncio
async def test_simultaneous_execution_claims_once(monkeypatch):
    import asyncio

    _, _, key = await seed(monkeypatch)

    async def execute():
        async with SessionLocal() as session:
            return await execute_signal(session, key, book=book(), fee=FeeSchedule(0), now=NOW)

    results = await asyncio.gather(execute(), execute())
    assert sum(r.get("duplicate", False) for r in results) == 1


@pytest.mark.asyncio
async def test_expired_signal(monkeypatch):
    _, _, key = await seed(monkeypatch, max_signal_age_seconds=1)
    async with SessionLocal() as session:
        assert (await execute_signal(session, key, book=book(), fee=FeeSchedule(0), now=NOW))[
            "state"
        ] == "EXPIRED"


@pytest.mark.asyncio
async def test_emergency_pause(monkeypatch):
    _, _, key = await seed(monkeypatch)
    monkeypatch.setattr(settings, "copy_enabled", False)
    async with SessionLocal() as session:
        assert (await execute_signal(session, key, book=book(), fee=FeeSchedule(0), now=NOW))[
            "state"
        ] == "CANCELLED"


@pytest.mark.asyncio
async def test_missing_fee_skips(monkeypatch):
    _, _, key = await seed(monkeypatch)
    async with SessionLocal() as session:
        result = await execute_signal(session, key, book=book(), fee=None, now=NOW)
        assert result["state"] == "SKIPPED" and "fee" in result["reason"]


@pytest.mark.asyncio
async def test_leader_reversal_cancels_pending_buy(monkeypatch):
    follower, trade, key = await seed(monkeypatch)
    async with SessionLocal() as session:
        await detect(
            session,
            follower,
            {
                **trade,
                "tx_hash": uuid4().hex,
                "side": "SELL",
                "timestamp": NOW - timedelta(seconds=1),
            },
        )
        await session.commit()
    async with SessionLocal() as session:
        result = await execute_signal(session, key, book=book(), fee=FeeSchedule(0), now=NOW)
        assert "reversed" in result["reason"]


@pytest.mark.asyncio
async def test_partial_fill_and_idempotent_official_settlement(monkeypatch):
    from app.copying.reconcile import settle_portfolio

    follower, _, key = await seed(monkeypatch, min_capacity_usd=0)
    shallow = book(asks=[{"price": ".5", "size": "100"}])
    async with SessionLocal() as session:
        result = await execute_signal(session, key, book=shallow, fee=FeeSchedule(0), now=NOW)
        assert result["state"] == "PARTIALLY_FILLED"
    async with SessionLocal() as session:
        # A 99c market alone cannot settle; an explicit proof is required.
        assert await settle_portfolio(session, follower.id) == 0
    async with SessionLocal() as session:
        await session.merge(
            MarketResolution(
                condition_id="test-market",
                winning_asset="test-asset",
                observed_at=NOW,
                raw={"closed": True},
            )
        )
        await session.commit()
    async with SessionLocal() as session:
        assert await settle_portfolio(session, follower.id) == 1
    async with SessionLocal() as session:
        assert await settle_portfolio(session, follower.id) == 0
        account = await session.get(Follower, follower.id)
        assert account.cash == pytest.approx(1005)
        resolution = await session.get(MarketResolution, "test-market")
        await session.delete(resolution)
        await session.commit()


def test_state_machine_rejects_illegal_transition():
    signal = CopySignal(state="FILLED")
    with pytest.raises(ValueError):
        transition(None, signal, "EXECUTION_ATTEMPT")


@pytest.mark.asyncio
async def test_timeout_read_retry_then_single_fill(monkeypatch):
    _, _, key = await seed(monkeypatch)
    async with SessionLocal() as session:
        result = await execute_signal(
            session, key, book={}, fee=None, now=NOW, data_unavailable=True
        )
        assert result["state"] == "DETECTED"
    async with SessionLocal() as session:
        result = await execute_signal(session, key, book=book(), fee=FeeSchedule(0), now=NOW)
        assert result["state"] == "FILLED"
    async with SessionLocal() as session:
        assert (await execute_signal(session, key, book=book(), fee=FeeSchedule(0), now=NOW))[
            "duplicate"
        ]


@pytest.mark.asyncio
async def test_depth_consumption_shared_across_followers(monkeypatch):
    follower, trade, key = await seed(monkeypatch, min_capacity_usd=0)
    second = Follower(
        id=uuid4().hex,
        initial_cash=1000,
        cash=1000,
        policy=follower.policy,
        created_at=NOW - timedelta(hours=1),
    )
    async with SessionLocal() as session:
        session.add(second)
        await session.commit()
        key2 = await detect(session, second, trade)
        signal = await session.get(CopySignal, key2)
        signal.detected_at = NOW - timedelta(seconds=1)
        await session.commit()
    shallow = book(asks=[{"price": ".5", "size": "100"}])
    async with SessionLocal() as session:
        first = await execute_signal(session, key, book=shallow, fee=FeeSchedule(0), now=NOW)
        assert first["shares"] == 10
    async with SessionLocal() as session:
        result = await execute_signal(session, key2, book=shallow, fee=FeeSchedule(0), now=NOW)
        assert result["state"] == "FAILED"
    async with SessionLocal() as session:
        account = await session.get(Follower, second.id)
        assert account.cash == 1000
