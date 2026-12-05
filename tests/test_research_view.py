"""Historical tape and incomplete artifacts must not appear live or break research."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.alpha.models import baseline_comparison
from app.alpha.research_view import sample_window
from app.db.alpha import MarketSample, ModelArtifact
from app.db.base import Base, utcnow
from app.db.evidence import DataState


@pytest.mark.parametrize("artifact", [None, [], {"evaluation": None}, {"evaluation": {"test": []}}])
def test_incomplete_report_has_no_baseline_verdict(artifact):
    assert baseline_comparison(artifact)["beats_both"] is None


@pytest.mark.parametrize(
    "age,status", [(1, "RECENT OBSERVATIONS"), (31, "HISTORICAL DATA"), (-10, "CLOCK SKEW")]
)
def test_recorded_sample_freshness_is_explicit(age, status):
    now = utcnow()
    samples = [
        SimpleNamespace(
            market="m",
            asset=asset,
            midpoint=mid,
            features={"market_title": "Sports match"},
            received_at=now - timedelta(seconds=age),
        )
        for asset, mid in (("yes", 0.3), ("no", 0.7), ("yes", 0.3), ("no", 0.7))
    ]
    window = sample_window(samples, now)
    assert window["status"] == status
    assert window["markets"][0]["outcomes_with_price_changes"] == 0
    samples[-1].midpoint = 0.6
    assert sample_window(samples, now)["markets"][0]["outcomes_with_price_changes"] == 1
    assert sample_window([], now)["status"] == "NO OBSERVATIONS"


async def test_research_api_survives_bad_saved_model_and_marks_old_tape(
    client, tmp_path, monkeypatch
):
    from app.db.session import get_session
    from app.main import app

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/research.db")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async def session_override():
        async with factory() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, session_override)
    old = utcnow() - timedelta(hours=2)
    try:
        async with factory() as session:
            session.add(
                ModelArtifact(
                    id="incomplete",
                    name="markout_pilot",
                    category="Sports",
                    horizon=5,
                    status="RESEARCH PILOT",
                    enabled=False,
                    artifact={
                        "evaluation": {"test": {"rmse": float("nan")}},
                        "test_points": [None, {"actual": 0, "predicted": float("inf")}],
                        "features": None,
                        "coef": "missing",
                        "limitations": [None, "No economic validation"],
                    },
                )
            )
            session.add(DataState(key="feed:alpha_market", value={"status": "STOPPED"}))
            for asset, mid in (("yes", 0.3), ("no", 0.7)):
                session.add(
                    MarketSample(
                        id=asset,
                        asset=asset,
                        market="m",
                        outcome=asset,
                        category="Sports",
                        source_at=old,
                        received_at=old,
                        persisted_at=old,
                        connection="one",
                        bid=mid - 0.01,
                        ask=mid + 0.01,
                        midpoint=mid,
                        features={"market_title": "Sports match"},
                        book={},
                    )
                )
            await session.commit()
        response = await client.get("/product/alpha/research")
        assert response.status_code == 200
        data = response.json()
        assert data["recorded_data"]["samples"] == 2
        assert data["recorded_data"]["markets"] == 1
        assert data["sample_window"]["status"] == "HISTORICAL DATA"
        assert data["sample_window"]["recorder"]["status"] == "STOPPED"
        model = data["models"][0]
        assert model["baseline_comparison"]["beats_both"] is None
        assert model["test_points"] == model["features"] == model["coefficients"] == []
        assert model["evaluation"]["test"]["rmse"] is None
        assert data["model_readiness"]["fill_probability"] == "INSUFFICIENT DATA"
    finally:
        await engine.dispose()
