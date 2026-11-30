"""Engineering scenarios only; none of these fixtures are profitability evidence."""

from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.alpha.edge import complete_set, fractional_kelly, route_options
from app.alpha.feed import BookRecorder
from app.alpha.intelligence import consensus, estimate
from app.alpha.models import predict
from app.alpha.orders import conservative_queue, order_transition
from app.db.base import utcnow


def snapshot(asset="a", bid=0.4, ask=0.5, depth=100, now=None):
    now = now or utcnow()
    return {
        "event_type": "book",
        "asset_id": asset,
        "market": "m",
        "timestamp": str(int(now.timestamp() * 1000)),
        "bids": [{"price": bid, "size": depth}],
        "asks": [{"price": ask, "size": depth}],
    }


def recorder():
    return BookRecorder(
        {"a": {"market": "m", "outcome": "Actual No", "category": "Sports"}}, sample_seconds=1
    )


def test_recorder_source_time_dedup_and_absolute_delta():
    now = utcnow()
    r = recorder()
    ev = snapshot(now=now - timedelta(seconds=1))
    tape, samples = r.consume(ev, now)
    assert len(tape) == len(samples) == 1
    assert samples[0]["outcome"] == "Actual No"
    assert samples[0]["features"]["ingestion_latency_seconds"] >= 1
    assert r.consume(ev, now) == ([], [])
    change = {
        "event_type": "price_change",
        "market": "m",
        "timestamp": str(int((now + timedelta(seconds=2)).timestamp() * 1000)),
        "price_changes": [
            {
                "asset_id": "a",
                "price": 0.4,
                "size": 50,
                "side": "BUY",
                "best_bid": 0.4,
                "best_ask": 0.5,
            }
        ],
    }
    _, rows = r.consume(change, now + timedelta(seconds=2))
    assert rows[0]["features"]["bid_depth_1"] == 50
    assert rows[0]["features"]["trade_count_60s"] == 0


@pytest.mark.parametrize("mutation", ["cross", "future", "negative", "mismatch"])
def test_bad_market_data_rejected(mutation):
    now = utcnow()
    ev = snapshot(now=now)
    if mutation == "cross":
        ev["bids"][0]["price"] = 0.7
    if mutation == "future":
        ev["timestamp"] = str(int((now + timedelta(seconds=5)).timestamp() * 1000))
    if mutation == "negative":
        ev["asks"][0]["size"] = -1
    if mutation == "mismatch":
        ev["market"] = "wrong"
    with pytest.raises(ValueError):
        recorder().consume(ev, now)


def test_delta_cannot_initialize_book_and_out_of_order_resnapshots():
    now = utcnow()
    r = recorder()
    delta = {
        "event_type": "price_change",
        "market": "m",
        "timestamp": str(int(now.timestamp() * 1000)),
        "price_changes": [{"asset_id": "a", "price": 0.4, "size": 20, "side": "BUY"}],
    }
    tape, samples = r.consume(delta, now)
    assert tape and not samples
    r.consume(snapshot(now=now), now)
    with pytest.raises(ValueError):
        r.consume(snapshot(now=now - timedelta(seconds=1)), now)


def test_split_fills_not_independent_and_small_sample_abstains():
    rows = [{"market": "same", "value": 0.2} for _ in range(300)]
    e = estimate(rows)
    assert e["independent_market_groups"] == 1
    assert e["information_edge_score"] is None
    assert e["posterior_mean"] < 0.01


def test_unknown_wallets_do_not_count_as_independent_experts():
    flows = [dict(wallet=str(i), side="BUY", size=10, price=0.5) for i in range(10)]
    skills = {str(i): {"lower": 0.02, "information_edge_score": 70} for i in range(10)}
    c = consensus(flows, [], skills)
    assert len(c["clusters"]) == 1
    assert sum(x["weight"] for x in c["components"]) == pytest.approx(0.02)
    assert c["fair_probability"] is None


def complete_fixture(now, depth=100, ask=0.45):
    samples = []
    for asset in ("a", "b"):
        book = snapshot(asset=asset, bid=ask - 0.01, ask=ask, depth=depth, now=now)
        samples.append(
            SimpleNamespace(
                asset=asset,
                market="m",
                outcome=asset,
                book=book,
                bid=ask - 0.01,
                ask=ask,
                source_at=now,
                received_at=now,
            )
        )
    definition = SimpleNamespace(
        observed_at=now,
        proof={
            "contract": {
                "condition_id": "m",
                "tokens": [{"token_id": "a"}, {"token_id": "b"}],
                "closed": False,
                "active": True,
                "accepting_orders": True,
                "neg_risk": False,
                "minimum_order_size": 5,
            },
            "fee": {"ao": True, "fd": {"r": 0.05, "e": 1}},
        },
    )
    return samples, definition


def test_arbitrage_after_fees_depth_and_proof():
    now = utcnow()
    samples, d = complete_fixture(now)
    result = complete_set(samples, d, now=now)
    assert result["expected_profit"] > 0
    assert result["capital_required"] <= 25
    assert not result["execution_eligible"]  # no assertion of live atomicity
    assert result["net_edge"] < result["theoretical_edge"]
    d.proof["contract"]["tokens"][1]["token_id"] = "unrelated"
    assert complete_set(samples, d, now=now)["net_edge"] is None


def test_theoretical_arb_can_be_unexecutable():
    now = utcnow()
    samples, d = complete_fixture(now, depth=2)
    result = complete_set(samples, d, now=now)
    assert result["theoretical_edge"] > 0
    assert result["net_edge"] is None
    samples, d = complete_fixture(now, ask=0.49)
    result = complete_set(samples, d, now=now)
    assert result["theoretical_edge"] > 0 and result["expected_profit"] < 0
    samples, d = complete_fixture(now, depth=10000)
    result = complete_set(samples, d, now=now, budget=25)
    assert result["expected_profit"] > 0 and result["capital_required"] <= 25


def test_queue_touch_not_fill_partial_and_unknown_order_no_retry():
    now = utcnow()
    order = SimpleNamespace(
        placed_at=now,
        expires_at=now + timedelta(seconds=30),
        side="BUY",
        limit_price=0.4,
        queue_ahead=100,
        shares=10,
    )

    def trade(q, at=1):
        return SimpleNamespace(
            kind="last_trade_price",
            valid=True,
            source_at=now + timedelta(seconds=at),
            received_at=now + timedelta(seconds=at),
            raw={"side": "SELL", "price": 0.4, "size": q},
        )

    assert conservative_queue(order, [trade(100)])["simulated_shares"] == 0
    assert conservative_queue(order, [trade(105)])["simulated_shares"] == 5
    assert conservative_queue(order, [trade(1000, 0)])["simulated_shares"] == 0
    unknown = SimpleNamespace(state="UNKNOWN", detail={})
    with pytest.raises(ValueError):
        order_transition(unknown, "SUBMITTED", now)


def test_unsupported_models_and_negative_options_abstain():
    assert predict(None, [None] * 10, utcnow(), "Sports", 30)["mean"] is None
    assert route_options(-1, None, None)["choice"] == "SKIP"
    assert route_options(0.1, None, None)["choice"] == "TAKER"
    assert route_options(0.1, 0.3, None)["choice"] == "MAKER"
    assert fractional_kelly(0.55, 0.04, 0.52) == 0
    with pytest.raises(ValueError):
        fractional_kelly(0.6, 0.02, 0.5, 1)


@pytest.mark.asyncio
async def test_alpha_api_readiness_and_auth(client):
    r = await client.get("/product/alpha/status")
    assert r.status_code == 200 and r.json()["live_operational"] is False
    r = await client.get("/product/alpha/research")
    assert r.status_code == 200
    assert r.json()["model_readiness"]["fill_probability"] == "INSUFFICIENT DATA"
    r = await client.post(
        "/product/alpha/execute", json={"decision_id": "none"}, headers={"Authorization": ""}
    )
    assert r.status_code in (401, 403)


@pytest.mark.asyncio
async def test_current_opportunities_rank_dollars_and_exclude_superseded(client):
    from app.db.alpha import AlphaDecision
    from app.db.session import SessionLocal

    now = utcnow()
    async with SessionLocal() as s:
        for ident, asset, age, per_share, dollars in (
            ("rank:old", "rank:a", 20, 0.5, 10),
            ("rank:new", "rank:a", 1, 0.2, 1),
            ("rank:larger", "rank:b", 2, 0.1, 2),
            ("rank:unknown", "rank:c", 0, None, None),
        ):
            s.add(
                AlphaDecision(
                    id=ident,
                    at=now - timedelta(seconds=age),
                    market=asset,
                    asset=asset,
                    strategy="TEST_RANK",
                    action="SKIP",
                    status="RESEARCH",
                    net_edge=per_share,
                    detail={"edge": {"expected_profit": dollars}},
                )
            )
        await s.commit()
    r = await client.get("/product/alpha/opportunities?strategy=TEST_RANK&current=true")
    assert r.status_code == 200
    assert [x["id"] for x in r.json()["items"]] == ["rank:larger", "rank:new", "rank:unknown"]


@pytest.mark.asyncio
async def test_paused_router_does_not_treat_stale_book_as_maker_evidence(monkeypatch):
    from sqlalchemy import select

    from app.alpha.router import evaluate_cycle
    from app.config import settings
    from app.db.alpha import AlphaDecision, MarketSample, PaperOrderObservation
    from app.db.session import SessionLocal

    now = utcnow() + timedelta(days=1)
    monkeypatch.setattr(settings, "alpha_enabled", True)
    monkeypatch.setattr(settings, "use_fixtures", False)
    async with SessionLocal() as s:
        s.add(
            MarketSample(
                id="paused:stale",
                asset="paused:stale",
                market="paused:stale",
                outcome="No",
                category="unknown",
                source_at=now - timedelta(seconds=90),
                received_at=now,
                persisted_at=now,
                connection="engineering",
                bid=0.4,
                ask=0.5,
                midpoint=0.45,
                features={"bid_depth_1": 100},
                book={},
            )
        )
        await s.commit()
    await evaluate_cycle(now)
    async with SessionLocal() as s:
        decision = (
            await s.execute(select(AlphaDecision).where(AlphaDecision.asset == "paused:stale"))
        ).scalar_one()
        assert decision.detail["risk"]["fresh"] is False
        assert (
            not (
                await s.execute(
                    select(PaperOrderObservation).where(
                        PaperOrderObservation.decision_id == decision.id
                    )
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
async def test_markout_never_borrows_a_far_future_quote():
    from sqlalchemy import select

    from app.alpha.markouts import generate_markouts
    from app.db.alpha import MarketSample, Markout, MarkoutAnchor
    from app.db.session import SessionLocal

    now = utcnow()
    async with SessionLocal() as s:
        s.add(
            MarkoutAnchor(
                id="test:missing",
                kind="DECISION",
                asset="test:a",
                market="test:m",
                category="Sports",
                side="BUY",
                event_at=now - timedelta(seconds=20),
                known_at=now - timedelta(seconds=20),
                price=0.5,
                features={},
            )
        )
        s.add(
            MarketSample(
                id="test:future",
                asset="test:a",
                market="test:m",
                outcome="No",
                category="Sports",
                source_at=now,
                received_at=now,
                persisted_at=now,
                connection="test",
                bid=0.6,
                ask=0.7,
                midpoint=0.65,
                features={},
                book={},
            )
        )
        await s.commit()
    await generate_markouts(now)
    async with SessionLocal() as s:
        mark = (
            await s.execute(
                select(Markout).where(Markout.anchor_id == "test:missing", Markout.horizon == 1)
            )
        ).scalar_one()
        assert mark.status == "MISSING_COVERAGE" and mark.value is None


@pytest.mark.asyncio
async def test_atomic_paper_complete_set_uses_existing_ledger_and_dedup(monkeypatch):
    from sqlalchemy import delete, select

    from app.alpha import execution
    from app.config import settings
    from app.copying.risk import CopyPolicy
    from app.copying.simulator import FeeSchedule
    from app.db.alpha import AlphaDecision
    from app.db.evidence import CopyFill, CopyPosition, DataState, Follower
    from app.db.models import Market
    from app.db.session import SessionLocal

    now = utcnow()
    samples, definition = complete_fixture(now)

    class Client:
        async def get_resolution(self, cid):
            return definition.proof["contract"]

        async def get_fee_info(self, cid):
            return definition.proof["fee"]

    async def quote(signal):
        return next(s.book for s in samples if s.asset == signal.asset), FeeSchedule(0.05, 1)

    monkeypatch.setattr(execution, "get_client", lambda: Client())
    monkeypatch.setattr(execution, "fetch_execution_data", quote)
    monkeypatch.setattr(settings, "alpha_paper_execute", True)
    async with SessionLocal() as s:
        await s.merge(
            Market(
                condition_id="m",
                question="Engineering fixture",
                outcomes=["a", "b"],
                clob_token_ids=["a", "b"],
                category="Sports",
            )
        )
        s.add(
            Follower(
                id="alpha-test-account",
                initial_cash=1000,
                cash=1000,
                policy=CopyPolicy(paused=False, max_daily_loss_fraction=0.5).model_dump(),
            )
        )
        previous_control = await s.get(DataState, "copy_control")
        previous_control_value = dict(previous_control.value) if previous_control else None
        await s.merge(DataState(key="copy_control", value={"paused": False}))
        s.add(
            AlphaDecision(
                id="alpha-test-decision",
                at=now,
                market="m",
                asset="a",
                strategy="ARBITRAGE",
                action="WAIT",
                status="PAPER CANDIDATE",
                net_edge=0.05,
                detail={"edge": {"expected_profit": 0.5}},
            )
        )
        await s.commit()
    provider = execution.PaperExecutionProvider()
    result = await provider.execute("alpha-test-decision", "alpha-test-account")
    assert result["state"] == "FILLED", result
    again = await provider.execute("alpha-test-decision", "alpha-test-account")
    assert again["duplicate"]
    async with SessionLocal() as s:
        f = await s.get(Follower, "alpha-test-account")
        lots = list(
            (
                await s.execute(select(CopyPosition).where(CopyPosition.follower_id == f.id))
            ).scalars()
        )
        fills = list(
            (await s.execute(select(CopyFill).where(CopyFill.follower_id == f.id))).scalars()
        )
        assert len(lots) == len(fills) == 2
        assert lots[0].shares == lots[1].shares
        assert f.cash + sum(lot.cost for lot in lots) == pytest.approx(1000)
        if previous_control_value is None:
            await s.execute(delete(DataState).where(DataState.key == "copy_control"))
        else:
            await s.merge(DataState(key="copy_control", value=previous_control_value))
        await s.commit()
