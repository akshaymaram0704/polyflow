"""No hindsight scaling, pooled challenger cash or daily bankroll replenishment."""

from copy import deepcopy
from datetime import UTC, datetime

import pytest

from app.copying.simulator import FeeSchedule
from app.nba import bankroll
from app.nba.edge import compare


def entry(model="base"):
    return dict(
        policy=bankroll.POLICY,
        model_id=model,
        selected_asset="home",
        outcomes=[dict(asset="home", cost=20, fill=dict(shares=40))],
    )


def test_fifteen_entries_exhaust_cash_and_sixteenth_is_a_recorded_no_bet():
    journal = {}
    for i in range(16):
        saved = bankroll.reserve(entry(), journal, {})
        journal[str(i)] = saved
        assert bool(saved["selected_asset"]) == (i < 15)
    assert bankroll.balance(journal, {}, "base")["available_cash"] == 0
    assert journal["15"]["no_bet_reason"].startswith("Insufficient")
    assert bankroll.reserve(entry("challenger"), journal, {})["selected_asset"] == "home"


def test_official_payout_releases_cash_but_pending_and_losses_do_not():
    journal = {str(i): entry() for i in range(15)}
    won = bankroll.balance(journal, {"0": dict(pnl=20)}, "base")
    assert won == dict(
        initial_capital=300,
        available_cash=40,
        pending_cost=280,
        realized_pnl=20,
        equity_at_cost=320,
    )
    lost = bankroll.balance(journal, {"0": dict(pnl=-20)}, "base")
    assert lost["available_cash"] == 0 and lost["equity_at_cost"] == 280


def test_legacy_policy_is_preserved_and_does_not_mix_with_new_capital():
    legacy = entry()
    legacy["policy"] = "nba-forward-v1"
    before = deepcopy(legacy)
    assert bankroll.balance({"old": legacy}, {"old": dict(pnl=15)}, "base")["available_cash"] == 300
    assert legacy == before


def test_depth_filling_only_19_dollars_cannot_pass_the_twenty_dollar_minimum():
    now = datetime(2026, 12, 2, 23, 40, tzinfo=UTC)
    book = dict(
        timestamp=now.timestamp() * 1000,
        bids=[dict(price=".39", size="1000")],
        asks=[dict(price=".40", size="470")],
        min_order_size=5,
    )
    result = compare(0.6, book, FeeSchedule(0.05), now)
    assert 19 < result["cost"] < 20
    assert not result["cost_qualified"]
    assert any("$20 minimum" in b for b in result["blockers"])
    book["asks"][0]["size"] = "1000"
    result = compare(0.6, book, FeeSchedule(0.05), now)
    assert result["cost"] == pytest.approx(20, abs=1e-6)
    assert result["cost_qualified"] and result["entry_budget"] == 20
