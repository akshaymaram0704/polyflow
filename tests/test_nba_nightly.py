"""Night accounting keeps pending exposure, omitted games, versions and payouts distinct."""

from datetime import UTC, datetime

import pytest

from app.nba.nightly import report, update_slate, week_report
from app.nba.sources import digest

NOW = datetime(2026, 12, 3, 3, tzinfo=UTC)
MODELS = [
    dict(key="baseline", label="Team model", id="base"),
    dict(key="availability", label="Availability challenger", id="injury"),
]


def game(gid):
    return dict(id=gid, at="2026-12-03T00:00:00+00:00", away_name="Away", home_name="Home")


def frozen(gid, selected="home", model="base"):
    return dict(
        model_id=model,
        game=game(gid),
        frozen_at="2026-12-02T23:35:00+00:00",
        selected_asset=selected,
        condition="nightly-condition",
        rules_sha256=digest("rules"),
        outcomes=[
            dict(
                asset="home",
                side="home",
                outcome="Home",
                midpoint=0.4,
                cost=10,
                fill=dict(shares=24, price=0.4, fees=0.4),
            ),
            dict(
                asset="away",
                side="away",
                outcome="Away",
                midpoint=0.6,
                cost=10,
                fill=dict(shares=16, price=0.6, fees=0.4),
            ),
        ],
    )


def slate():
    return update_slate(
        None, [game(g) for g in ["win", "loss", "pending", "no-bet", "missed"]], [], NOW
    )


def test_night_reports_net_profit_and_roi_on_settled_stake_only():
    observations = {g: frozen(g) for g in ["win", "loss", "pending"]}
    observations["no-bet"] = frozen("no-bet", None)
    observations["wrong-model"] = frozen("win", model="other-model")
    other_night = frozen("previous")
    other_night["game"]["at"] = "2026-12-02T00:00:00+00:00"
    observations["previous"] = other_night
    results = {
        "win": dict(winning_asset="home", pnl=14, cost=10),
        "loss": dict(winning_asset="away", pnl=-10, cost=10),
    }
    result = report("2026-12-02", slate(), observations, results, MODELS, NOW)
    base, injury = result["models"]
    assert base["bets"] == 3 and base["pending_bets"] == 1 and base["settled_bets"] == 2
    assert base["total_stake"] == 30 and base["settled_stake"] == 20 and base["pending_stake"] == 10
    assert base["realized_pnl"] == 4 and base["settled_roi"] == 0.2
    assert base["fees"] == pytest.approx(1.2)
    assert (
        base["wins"] == 1
        and base["losses"] == 1
        and base["no_bets"] == 1
        and base["missed_games"] == 1
    )
    assert base["expected_games"] == 5 and not base["complete"]
    assert injury["bets"] == 0 and injury["realized_pnl"] is None and injury["settled_roi"] is None
    assert result["paper_only"]


def test_pending_and_skipped_games_are_never_reported_as_zero_profit_losses():
    r = report("2026-12-02", slate(), {"pending": frozen("pending")}, {}, MODELS, NOW)["models"][0]
    assert r["realized_pnl"] is None and r["settled_roi"] is None and r["losses"] == 0
    assert all(g["pnl"] is None for g in r["games"])
    assert r["pending_stake"] == 10


def test_waiting_vs_missing_window_and_exact_injury_blocker_are_preserved():
    window = datetime(2026, 12, 2, 23, 35, tzinfo=UTC)
    s = update_slate(
        None,
        [game("one")],
        [dict(game=game("one"), challenger={"reason": "Official report stale"})],
        window,
    )
    before = report("2026-12-02", s, {}, {}, MODELS, window)["models"][0]
    assert before["waiting_games"] == 1
    after = report("2026-12-02", s, {}, {}, MODELS, NOW)
    assert after["models"][1]["games"][0]["reason"] == "Official report stale"
    assert after["models"][1]["missed_games"] == 1
    assert update_slate(s, [], [], NOW)["games"] == s["games"]


def test_journal_reconstructs_game_if_schedule_snapshot_is_missing():
    r = report("2026-12-02", {}, {"one": frozen("one")}, {}, MODELS, NOW)["models"][0]
    assert r["expected_games"] == 1 and r["pending_bets"] == 1


def test_new_plan_excludes_legacy_entries_and_shows_cash_skip_reason():
    from app.nba import bankroll

    old = {**frozen("old"), "policy": "nba-forward-v1"}
    new = {**frozen("new", None), "policy": bankroll.POLICY, "no_bet_reason": "Cash exhausted"}
    s = {"paper_plan": bankroll.PLAN}
    r = report("2026-12-02", s, {"old": old, "new": new}, {}, MODELS, NOW)
    model = r["models"][0]
    assert model["expected_games"] == 1 and model["no_bets"] == 1
    assert model["games"][0]["reason"] == "Cash exhausted"
    assert model["bankroll"]["available_cash"] == 300
    assert r["paper_plan"]["minimum_stake"] == 20


def test_week_weights_stake_keeps_pending_separate_and_excludes_other_policies_and_dates():
    from copy import deepcopy

    from app.nba import bankroll

    first = report("2026-12-02", {"paper_plan": bankroll.PLAN}, {}, {}, MODELS, NOW)
    first["models"][0].update(
        bets=1,
        wins=1,
        settled_bets=1,
        total_stake=20,
        settled_stake=20,
        realized_pnl=20,
        fees=0.5,
    )
    second = deepcopy(first)
    second["day"] = "2026-12-03"
    second["models"][0].update(
        bets=3,
        wins=0,
        losses=2,
        settled_bets=2,
        pending_bets=1,
        total_stake=60,
        settled_stake=40,
        pending_stake=20,
        realized_pnl=-40,
        fees=1.5,
    )
    # A changed model with the same label must remain its own cohort.
    variant = {**second["models"][0], "model_id": "base-v2"}
    second["models"].append(variant)
    legacy = {**first, "day": "2026-12-01", "policy": "nba-forward-v1"}
    later = {**first, "day": "2026-12-09"}
    now = datetime(2026, 12, 5, 18, tzinfo=UTC)
    week = week_report([later, second, legacy, first], now)
    base, injury, changed = week["models"]
    assert week["start"] == "2026-12-02" and week["end"] == "2026-12-08"
    assert week["recorded_days"] == 2
    assert week["unrecorded_days"] == ["2026-12-04", "2026-12-05"]
    assert base["realized_pnl"] == -20 and base["fees"] == 2
    assert base["total_stake"] == 80 and base["pending_stake"] == 20
    assert base["settled_roi"] == pytest.approx(-20 / 60)
    assert injury["realized_pnl"] is None and injury["settled_roi"] is None
    assert changed["model_id"] == "base-v2" and changed["realized_pnl"] == -40
    assert week_report([legacy], now) is None


async def test_settlement_reconciliation_runs_without_schedule_collection(monkeypatch):
    from app.db.evidence import DataState
    from app.db.session import SessionLocal
    from app.nba import service

    monkeypatch.setattr(service.settings, "nba_enabled", True)
    monkeypatch.setattr(service.settings, "use_fixtures", False)
    monkeypatch.setattr(service, "utcnow", lambda: NOW)
    calls = []

    class Client:
        async def get_resolution(self, condition):
            calls.append(condition)
            return dict(
                condition_id=condition,
                closed=True,
                description="rules",
                tokens=[dict(token_id="home", winner=True), dict(token_id="away", winner=False)],
            )

    monkeypatch.setattr(service, "get_client", lambda: Client())
    async with SessionLocal() as s:
        s.add(DataState(key="nba:f:base:one", value=frozen("one")))
        await s.commit()
    await service.reconcile()
    async with SessionLocal() as s:
        result = (await s.get(DataState, "nba:s:base:one")).value
        assert result["pnl"] == 14 and result["cost"] == 10
        assert (await s.get(DataState, "nba:c:base:one")).value["at"] == NOW.isoformat()
        assert (await s.get(DataState, "nba:settlement_health")).value["status"] == "CHECKED"
    await service.reconcile()
    assert calls.count("nightly-condition") == 1
