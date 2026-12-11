"""Synthetic mechanism tests; real performance is evaluated on captured tape only."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from app.alpha.models import FEATURES, baseline_comparison
from research.price_training import benchmark


def examples():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return [
        {
            "id": str(i),
            "market": str(i % 12),
            "asset": str(i % 12),
            "at": (start + timedelta(seconds=i * 10)).isoformat(),
            "known_at": (start + timedelta(seconds=i * 10 + 5)).isoformat(),
            "source": "RECORDED_MICROSTRUCTURE",
            "features": [float(i % 7) / 10] * len(FEATURES),
            "target": (i % 7) * 0.001,
        }
        for i in range(240)
    ]


def test_holdout_targets_cannot_change_selected_alpha(tmp_path):
    a = examples()
    b = deepcopy(a)
    for r in b[192:]:
        r["target"] = -r["target"] * 100
    x = benchmark(a, tmp_path / "a")
    y = benchmark(b, tmp_path / "b")
    assert x["comparison"]["selected_alpha"] == y["comparison"]["selected_alpha"]
    assert x["artifact"]["coef"] == y["artifact"]["coef"]
    assert x["evaluation"]["test"]["rmse"] != y["evaluation"]["test"]["rmse"]
    assert not x["artifact"]["enabled"] and not x["comparison"]["production_promotion"]
    frozen = json.loads((tmp_path / "a/frozen-candidate.json").read_text())
    assert frozen["validation_labels_end"] < frozen["test_start"]
    assert frozen["dataset_sha256"] == x["dataset_sha256"]


def test_frozen_holdout_reused_and_changed_data_rejected(tmp_path):
    data = examples()
    first = benchmark(data, tmp_path)
    assert benchmark(data, tmp_path) == first
    data[-1]["target"] += 1
    with pytest.raises(ValueError, match="Frozen holdout"):
        benchmark(data, tmp_path)


@pytest.mark.parametrize(
    "test,status",
    [
        ({}, "NOT EVALUATED"),
        ({"rmse": 0.01, "zero_move_rmse": 0.02, "mean_baseline_rmse": 0.03}, "LOWER TEST ERROR"),
        (
            {"rmse": 0.01, "zero_move_rmse": 0.02, "mean_baseline_rmse": 0.005},
            "BASELINES NOT BEATEN",
        ),
        (
            {"rmse": float("nan"), "zero_move_rmse": 0.02, "mean_baseline_rmse": 0.03},
            "NOT EVALUATED",
        ),
    ],
)
def test_display_uses_actual_saved_baselines(test, status):
    assert baseline_comparison({"evaluation": {"test": test}})["status"] == status
