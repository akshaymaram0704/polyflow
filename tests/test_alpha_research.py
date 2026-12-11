"""Research contract tests with labelled engineering inputs, not empirical evidence."""

import json
from types import SimpleNamespace

import pytest

from app.alpha.models import FEATURES, portable_predict, predict
from app.db.base import utcnow
from research.alpha import economic_metrics, train_group
from research.execution_models import calibration, train_execution_regression, train_fill
from research.portfolio_risk import ruin_experiment


def test_research_refuses_missing_and_synthetic_observations():
    assert train_group([])["status"] == "INSUFFICIENT DATA"
    assert train_group([{"source": "synthetic"}])["eligible_markets"] == 0
    assert train_fill([])["status"] == "UNTRAINED"
    assert train_execution_regression([])["status"] == "UNTRAINED"
    assert ruin_experiment([])["results"] is None


def test_portable_linear_predict_and_temporal_model_gate():
    from datetime import timedelta

    now = utcnow()
    a = {
        "features": list(FEATURES),
        "impute": [0] * 10,
        "center": [0] * 10,
        "scale": [1] * 10,
        "kind": "ridge",
        "coef": [0.1] + [0] * 9,
        "intercept": 0.01,
        "min": [-1] * 10,
        "max": [1] * 10,
        "uncertainty_penalty": 0.01,
        "validation": {},
        "outcomes_known_through": (now - timedelta(hours=1)).isoformat(),
    }
    assert portable_predict(a, [0.5] + [None] * 9) == pytest.approx(0.06)
    row = SimpleNamespace(
        artifact=a,
        enabled=True,
        status="VALIDATED",
        category="Sports",
        horizon=30,
        created_at=now - timedelta(minutes=1),
        id="engineering-fixture",
    )
    assert predict(row, [0.5] + [0] * 9, now, "Sports", 30)["mean"] == pytest.approx(0.06)
    a["outcomes_known_through"] = (now + timedelta(minutes=1)).isoformat()
    assert predict(row, [0.5] + [0] * 9, now, "Sports", 30)["status"] == "FUTURE ARTIFACT"


def test_fill_calibration_includes_zero_and_one_once():
    result = calibration([0, 0.2, 0.4, 0.6, 0.8, 1], [0, 0, 0, 1, 1, 1])
    assert sum(r["count"] for r in result) == 6


def test_model_selection_utility_uses_actual_scenario_dollars():
    rows = [
        dict(target=0.01, net_per_share=0.03, net_return=0.1, capital=4, entry_cost_allowance=0.01),
        dict(
            target=0.02, net_per_share=0.01, net_return=0.01, capital=9, entry_cost_allowance=0.01
        ),
    ]
    metrics = economic_metrics(rows, [0.2, 0.2], 0)
    assert metrics["net_pnl_per_opportunity"] == pytest.approx(0.245)
    assert metrics["mean_net_per_share"] == pytest.approx(0.02)


@pytest.mark.asyncio
async def test_model_identity_contains_category_and_horizon(tmp_path):
    from research.register_alpha import register

    report = {
        "models": {
            "Sports:5": {"status": "INSUFFICIENT DATA", "artifact": None},
            "Sports:30": {"status": "INSUFFICIENT DATA", "artifact": None},
        },
        "dataset_sha256": "engineering-fixture",
    }
    path = tmp_path / "models.json"
    path.write_text(json.dumps(report))
    ids = await register(path)
    assert len(set(ids)) == 2
    assert await register(path) == []
