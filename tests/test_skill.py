from datetime import UTC, datetime, timedelta

import pytest

from app.scoring.skill import skill_score

NOW = datetime(2026, 9, 1, tzinfo=UTC)


def observations(returns, *, same_market=False, cost=100, age=0):
    return [
        {
            "asset": str(i),
            "condition_id": "same" if same_market else str(i),
            "event_at": NOW - timedelta(days=age + i * 2),
            "known_at": NOW - timedelta(days=age + i * 2),
            "cost": cost,
            "pnl": cost * r,
        }
        for i, r in enumerate(returns)
    ]


@pytest.mark.parametrize("returns", [[], [0.9], [0.1] * 19])
def test_no_score_without_minimum_history(returns):
    result = skill_score(observations(returns), NOW)
    assert result["score"] is None and not result["eligible"]


def test_consistency_beats_lucky_loss_tail():
    steady = skill_score(observations([0.03, 0.04, 0.02, 0.05, 0.03] * 8), NOW)
    lumpy = skill_score(observations([-0.12, -0.16, 0.7, -0.14, -0.09] * 8), NOW)
    assert steady["score"] > lumpy["score"]


def test_loser_below_profitable():
    assert (
        skill_score(observations([-0.1] * 30), NOW)["score"]
        < skill_score(observations([0.1] * 30), NOW)["score"]
    )


def test_correlated_fill_spam_not_independent_evidence():
    result = skill_score(observations([0.1] * 1000, same_market=True), NOW)
    assert result["markets"] == 1 and result["score"] is None


def test_dollars_do_not_change_score():
    a = skill_score(observations([0.1, -0.02] * 20, cost=100), NOW)
    b = skill_score(observations([0.1, -0.02] * 20, cost=100000), NOW)
    assert a["score"] == b["score"]


@pytest.mark.parametrize("cost", [1e-12, 0, -5, float("nan"), float("inf")])
def test_tiny_and_invalid_capital_excluded(cost):
    assert skill_score(observations([1e10] * 30, cost=cost), NOW)["score"] is None


def test_extreme_returns_bounded_and_raw_loss_preserved():
    result = skill_score(observations([-1, 1e6] * 20), NOW)
    assert 0 <= result["score"] <= 100
    assert result["worst_opportunity_return"] == -1
    assert result["max_drawdown"] is None


def test_known_at_and_event_time_prevent_lookahead():
    history = observations([0.1] * 30)
    future = [{**r, "known_at": NOW + timedelta(days=1)} for r in history]
    assert skill_score(future, NOW)["markets"] == 0
    future_event = [{**r, "event_at": NOW + timedelta(days=1)} for r in history]
    assert skill_score(future_event, NOW)["markets"] == 0


def test_revision_and_duplicate_dont_inflate_confidence():
    history = observations([0.1] * 30)
    a = skill_score(history, NOW)
    assert skill_score(history * 3, NOW)["score"] == a["score"]
    revised = {**history[-1], "pnl": -100, "known_at": NOW + timedelta(days=1)}
    assert skill_score(history + [revised], NOW)["score"] == a["score"]
    assert skill_score(history + [revised], NOW + timedelta(days=2))["score"] < a["score"]


def test_inactivity_decays_confidence_and_score():
    a = skill_score(observations([0.2] * 30), NOW)
    b = skill_score(observations([0.2] * 30, age=365), NOW)
    assert b["confidence_weight"] < a["confidence_weight"]
    assert b["score"] < a["score"]


def test_recent_deterioration_vs_improvement():
    # Index zero is newest.
    a = skill_score(observations([-0.2] * 30 + [0.2] * 30), NOW)
    b = skill_score(observations([0.2] * 30 + [-0.2] * 30), NOW)
    assert a["score"] < b["score"]


def test_missing_fields_and_nonfinite_pnl():
    result = skill_score([{}, {**observations([0.1])[0], "pnl": float("nan")}], NOW)
    assert result["score"] is None and result["excluded"] == 2


def test_loss_exceeding_reported_basis_is_never_silently_discarded():
    normal = skill_score(observations([0.1] * 30), NOW)
    costly = skill_score(observations([-1.0001] + [0.1] * 29), NOW)
    assert costly["markets"] == 30
    assert costly["worst_opportunity_return"] == -1.0001
    assert costly["score"] < normal["score"]
