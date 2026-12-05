"""The pilot's preprocessing, time boundaries and promotion guard are testable."""

from datetime import timedelta

import pytest

from app.alpha.models import FEATURES, predict
from app.db.base import utcnow
from research.pilot import register, train


def rows():
    now = utcnow() - timedelta(days=1)
    return [
        dict(
            id=str(i),
            market=str(i % 3),
            asset=str(i % 3),
            at=(now + timedelta(seconds=10 * i)).isoformat(),
            known_at=(now + timedelta(seconds=10 * i + 5)).isoformat(),
            features=[float(i % 2) if i < 90 else 1000.0] * len(FEATURES),
            target=0.001 * (i % 2),
            source="RECORDED_MICROSTRUCTURE",
        )
        for i in range(150)
    ]


def test_pilot_train_only_transform_and_chronological_purge():
    data = rows()
    # A label crossing the training/validation boundary must not enter training.
    data[89]["known_at"] = data[91]["at"]
    r = train(data)
    assert r["status"] == "TRAINED RESEARCH PILOT"
    assert r["evaluation"]["train"]["observations"] == 89
    assert r["artifact"]["center"][0] < 1
    assert r["artifact"]["enabled"] is False
    assert r["evaluation"]["test"]["net_return"] is None
    from types import SimpleNamespace

    row = SimpleNamespace(
        id="pilot",
        artifact=r["artifact"],
        status="RESEARCH PILOT",
        enabled=False,
        category="Sports",
        horizon=5,
        created_at=utcnow(),
    )
    assert predict(row, [0] * len(FEATURES), utcnow(), "Sports", 5)["mean"] is None


def test_pilot_rejects_wrong_source_future_or_reordered_features():
    data = rows()
    data[0]["source"] = "SYNTHETIC"
    with pytest.raises(ValueError, match="recorded"):
        train(data)
    data = rows()
    data[0]["known_at"] = data[0]["at"]
    with pytest.raises(ValueError, match="full horizon"):
        train(data)
    with pytest.raises(ValueError, match="chronological"):
        train(list(reversed(rows())))


async def test_pilot_cannot_register_as_validated():
    with pytest.raises(ValueError, match="cannot enable"):
        await register({"status": "VALIDATED", "enabled": True})
