"""NBA forecasts cannot see future results or silently reuse a different frozen dataset."""

import copy
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from research.nba_outcomes import benchmark, normalize, predict


def games(n=600):
    start = datetime(2024, 1, 1, tzinfo=UTC)
    return [
        dict(
            id=str(i),
            at=(start + timedelta(hours=i * 12)).isoformat(),
            home="h",
            away="a",
            target=int(i % 3 != 0),
        )
        for i in range(n)
    ]


def test_future_result_and_embargo_do_not_leak_into_prediction():
    original = games(10)
    changed = copy.deepcopy(original)
    changed[4]["target"] = 1 - changed[4]["target"]
    a, b = predict(original, 20, 50), predict(changed, 20, 50)
    # Prediction at t4 and all predictions within the 48-hour embargo remain identical.
    np.testing.assert_equal(a[:8], b[:8])
    assert a[8] != b[8]
    for end in range(1, 10):
        np.testing.assert_equal(predict(original[:end], 20, 50), a[:end])


def test_frozen_nba_result_cannot_be_retuned_on_changed_data(tmp_path):
    rows = games()
    r = benchmark(rows, tmp_path)
    assert not r["production_promotion"] and r["profitability"] is None
    assert sum(s["model"]["games"] for s in r["splits"].values()) == len(rows)
    assert r == benchmark(rows, tmp_path)
    rows[-1]["target"] = 1 - rows[-1]["target"]
    with pytest.raises(ValueError, match="different data"):
        benchmark(rows, tmp_path)


def test_normalizer_excludes_duplicates_nonfinal_and_nongames():
    event = dict(
        id="1",
        season={"type": 2},
        status={"type": {"completed": True}},
        competitions=[
            dict(
                date="2025-01-01T00:00Z",
                neutralSite=False,
                competitors=[
                    dict(homeAway="home", score="100", team={"id": "1"}),
                    dict(homeAway="away", score="90", team={"id": "2"}),
                ],
            )
        ],
    )
    unfinished = copy.deepcopy(event)
    unfinished["status"]["type"]["completed"] = False
    tied = copy.deepcopy(event)
    tied["competitions"][0]["competitors"][1]["score"] = "100"
    rows, rejected = normalize([{"events": [event, event, unfinished, tied]}])
    assert len(rows) == 1 and rows[0]["target"] == 1
    assert rejected == {"duplicate": 1, "not_completed": 1, "invalid": 1}


async def test_nba_registration_cannot_enable_execution():
    from research.register_nba import register

    with pytest.raises(ValueError, match="disabled"):
        await register({"production_promotion": True, "teams": 30})
    with pytest.raises(ValueError, match="disabled"):
        await register({"production_promotion": False, "teams": 37})
