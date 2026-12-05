from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("sklearn")

from research.evaluate import build_snapshots, compare
from research.replay import allocation, replay


def test_one_capture_cannot_be_backdated():
    now = datetime(2026, 9, 8, tzinfo=UTC)
    rows = [
        {
            "wallet": "w",
            "asset": str(i),
            "condition_id": str(i),
            "cost": 100,
            "pnl": 10,
            "event_at": (now - timedelta(days=i * 5)).isoformat(),
            "known_at": now.isoformat(),
        }
        for i in range(100)
    ]
    assert build_snapshots(rows) == []
    assert compare([])["status"] == "insufficient_data"


def test_allocation_does_not_invent_copyability_or_expected_returns():
    rankings = [{"wallet": str(i), "skill_score": 90 - i} for i in range(10)]
    assert len(allocation(rankings, "top5_equal")) == 5
    assert sum(allocation(rankings, "top10_equal").values()) == pytest.approx(1)
    assert allocation(rankings, "quant_copyability") == {}
    assert allocation(rankings, "expected_return_risk") == {}


def test_no_fake_replay_from_missing_books():
    result = replay(signals=[], books=[], resolutions=[], rankings=[])
    assert result["net_return"] is None
    result = replay(
        signals=[],
        books=[],
        resolutions=[],
        rankings=[],
        latency=1,
        timestamp_resolution_seconds=60,
    )
    assert result["status"] == "unsupported_resolution"


def test_walk_forward_uses_earlier_cohorts_only():
    # Synthetic regression fixture validates mechanics, never research performance.
    import random

    rng = random.Random(7)
    start = datetime(2020, 1, 1, tzinfo=UTC)
    rows = []
    from research.evaluate import FEATURES

    for period in range(6):
        date = start + timedelta(days=100 * period)
        for wallet in range(40):
            values = {k: rng.uniform(0.1, 1) for k in FEATURES}
            rows.append(
                {
                    "wallet": str(wallet),
                    "as_of": date.isoformat(),
                    "label_end": (date + timedelta(days=90)).isoformat(),
                    "target": values["roi"] - 0.5 + rng.gauss(0, 0.1),
                    "features": values,
                }
            )
    result = compare(rows)
    assert result["status"] == "evaluated_research_only"
    assert result["untouched_test_date"] == rows[-1]["as_of"]
    assert not result["production_promotion"]
    assert all(
        f["as_of"] < result["untouched_test_date"]
        for folds in result["validation"].values()
        for f in folds
    )
