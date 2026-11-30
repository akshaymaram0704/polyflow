"""Preview/submission/close invariants, with controlled quotes and an isolated ledger."""

import asyncio
from dataclasses import asdict
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.alpha import paper_lab
from app.alpha.edge import complete_set
from app.alpha.presentation import decision_explanation
from app.config import settings
from app.copying.risk import CopyPolicy, size_budget
from app.copying.simulator import FeeSchedule, simulate_fill
from app.db.base import Base, utcnow
from app.db.evidence import CopyFill, DataState, Follower
from app.db.models import Market
from app.db.product import ObservedQuote
from app.services.portfolio import portfolio_view


def book(at=None):
    at = at or utcnow()
    return dict(
        asset_id="a",
        market="sports-test",
        timestamp=str(at.timestamp() * 1000),
        bids=[{"price": 0.49, "size": 1000}],
        asks=[{"price": 0.5, "size": 1000}],
        min_order_size=5,
        verified_at=at.isoformat(),
        verification_source="official_clob_rest",
    )


@pytest_asyncio.fixture
async def lab(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/lab.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(paper_lab, "SessionLocal", factory)
    monkeypatch.setattr(settings, "alpha_paper_execute", True)
    async with factory() as session:
        session.add(
            Follower(
                id="lab",
                initial_cash=1000,
                cash=1000,
                policy=CopyPolicy(paused=False, max_open_risk_fraction=0.1).model_dump(),
            )
        )
        session.add(DataState(key="copy_control", value={"paused": False}))
        session.add(
            Market(
                condition_id="sports-test",
                question="Sports test?",
                category="Sports",
                clob_token_ids=["a", "b"],
                outcomes=["Yes", "No"],
                active=True,
                closed=False,
            )
        )
        await session.commit()
    data = {"calls": 0, "ask": 0.5, "depth": 1000, "stamp": None}

    async def quote(asset, market):
        data["calls"] += 1
        b = book(data["stamp"])
        b["asks"][0].update(price=data["ask"], size=data["depth"])
        b["verified_at"] = utcnow().isoformat()
        fee = FeeSchedule(0.05)
        async with factory() as session:
            session.add(
                ObservedQuote(
                    asset=asset,
                    condition_id=market,
                    quote_at=utcnow(),
                    observed_at=utcnow(),
                    book=b,
                    bid=0.49,
                    ask=data["ask"],
                    fee=asdict(fee),
                )
            )
            await session.commit()
        return b, fee

    monkeypatch.setattr(paper_lab, "official_quote", quote)
    yield factory, data
    await engine.dispose()


async def test_preview_is_nonfinancial_concurrent_submit_once_then_close(lab):
    factory, data = lab
    p = await paper_lab.preview("lab", asset="a", budget=10)
    async with factory() as s:
        assert (await s.get(Follower, "lab")).cash == 1000
        assert (await s.execute(select(func.count()).select_from(CopyFill))).scalar() == 0
    results = await asyncio.gather(
        paper_lab.execute(p["id"], "lab"), paper_lab.execute(p["id"], "lab")
    )
    assert sorted(r.get("duplicate", False) for r in results) == [False, True]
    assert all(r["state"] == "FILLED" for r in results)
    async with factory() as s:
        v = await portfolio_view(s, "lab")
        assert v["reconciled"] and v["cash"] < 1000 and len(v["positions"]) == 1
        position = v["positions"][0]
    q = await paper_lab.preview("lab", position_id=position["id"])
    result = await paper_lab.execute(q["id"], "lab")
    assert result["state"] == "FILLED" and result["realized_pnl"] < 0
    async with factory() as s:
        v = await portfolio_view(s, "lab")
        assert v["reconciled"] and not v["positions"]
        assert v["cash"] == pytest.approx(1000 + v["realized_pnl"])
        assert (await s.execute(select(func.count()).select_from(CopyFill))).scalar() == 2


async def test_pause_expiry_and_changed_price_do_not_fill(lab):
    factory, data = lab
    p = await paper_lab.preview("lab", asset="a", budget=10)
    async with factory() as s:
        t = await s.get(DataState, "paper-ticket:" + p["id"])
        t.value = {**t.value, "at": (utcnow() - timedelta(minutes=2)).isoformat()}
        await s.commit()
    with pytest.raises(ValueError, match="expired"):
        await paper_lab.execute(p["id"], "lab")
    p = await paper_lab.preview("lab", asset="a", budget=10)
    data["ask"] = 0.515  # within spread policy, beyond approved 2% price collar
    r = await paper_lab.execute(p["id"], "lab")
    assert r["state"] == "REJECTED"
    data["ask"] = 0.5
    p = await paper_lab.preview("lab", asset="a", budget=10)
    async with factory() as s:
        c = await s.get(DataState, "copy_control")
        c.value = {"paused": True}
        await s.commit()
    assert (await paper_lab.execute(p["id"], "lab"))["state"] == "REJECTED"
    async with factory() as s:
        assert (await s.get(Follower, "lab")).cash == 1000
        assert (await s.execute(select(func.count()).select_from(CopyFill))).scalar() == 0


async def test_partial_depth_remainder_cancelled_and_cap_preserved(lab):
    factory, data = lab
    p = await paper_lab.preview("lab", asset="a", budget=10)
    data["depth"] = 60  # at most six shares; preview allowed ~19
    r = await paper_lab.execute(p["id"], "lab")
    assert r["partial"] and r["state"] == "CANCELLED" and r["fill"]["shares"] == 6
    async with factory() as s:
        f = await s.get(Follower, "lab")
        f.policy = {**f.policy, "max_open_risk_fraction": 0.001}
        await s.commit()
    p = await paper_lab.preview("lab", asset="a", budget=10)
    r = await paper_lab.execute(p["id"], "lab")
    assert r["state"] == "REJECTED" and "budget" in r["reason"]


def test_fresh_rest_proof_preserves_old_source_but_rejects_future_verification():
    now = utcnow()
    b = book(now - timedelta(hours=1))
    b["verified_at"] = now.isoformat()
    kwargs = dict(
        side="BUY",
        budget=10,
        shares_limit=10,
        limit_price=0.6,
        fee=FeeSchedule(0),
        execution_at=now,
        max_age=10,
        participation=0.1,
    )
    assert simulate_fill(b, **kwargs).shares == 10
    b.pop("verification_source")
    assert simulate_fill(b, **kwargs).shares == 0
    b["verification_source"] = "official_clob_rest"
    b["verified_at"] = (now + timedelta(seconds=1)).isoformat()
    assert simulate_fill(b, **kwargs).shares == 0


def test_daily_loss_and_open_cap_are_independent():
    old = CopyPolicy(max_daily_loss_fraction=0.03)
    assert old.max_open_risk_fraction == 0.03
    a = CopyPolicy(max_daily_loss_fraction=0.001, max_open_risk_fraction=0.1)
    b = CopyPolicy(max_daily_loss_fraction=0.5, max_open_risk_fraction=0.1)
    kw = dict(
        cash=990,
        equity=1000,
        positions=[dict(cost=10, wallet="x", condition_id="m", category="Sports")],
        wallet="y",
        market="n",
        category="Sports",
        confidence=1,
    )
    assert size_budget(a, **kw) == size_budget(b, **kw) > 0


def test_skip_explains_model_and_pause_separately():
    d = SimpleNamespace(
        at=utcnow(),
        strategy="SMART_MONEY_DIRECTIONAL",
        detail={"risk": {"global_paused": True, "fresh": True}, "edge": {"net_edge": None}},
    )
    e = decision_explanation(d)
    assert e["code"] == "MODEL_NOT_READY" and e["execution_paused"]
    d.detail["risk"]["fresh"] = False
    assert decision_explanation(d)["code"] == "STALE_DATA"


def test_verified_negative_risk_binary_pair_does_not_need_conversion():
    from tests.test_alpha import complete_fixture

    now = utcnow()
    samples, proof = complete_fixture(now)
    proof.proof["contract"]["neg_risk"] = True
    edge = complete_set(samples, proof, now=now)
    assert edge["status"] == "PAPER CANDIDATE" and edge["conversion_required"] is False
    proof.proof["contract"]["tokens"][1]["token_id"] = "wrong"
    assert complete_set(samples, proof, now=now)["status"] == "UNVERIFIED"
