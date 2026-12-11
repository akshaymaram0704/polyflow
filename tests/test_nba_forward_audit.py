from copy import deepcopy

import pytest

from app.nba.edge import settlement
from app.nba.journal import pack
from app.nba.sources import digest
from research.nba_forward_audit import audit


def evidence(gid, *, model="team", policy="paper-v2", winner=None, selected=True):
    home = dict(
        asset="home",
        outcome="Home",
        side="home",
        probability=0.7,
        midpoint=0.485,
        ask=0.49,
        cost=20.0,
        break_even=0.5,
        conditional_profit=8.0,
        fill=dict(
            notional=19.6,
            fees=0.4,
            shares=40,
            levels=[dict(shares=40, price=0.49, raw_price=0.489)],
        ),
    )
    frozen = dict(
        policy=policy,
        model_id=model,
        game=dict(id=gid, at="2026-12-11T00:00:00+00:00", home_name="Home", away_name="Away"),
        frozen_at="2026-12-10T23:30:00+00:00",
        home_probability=0.7,
        selected_asset="home" if selected else None,
        condition="condition-" + gid,
        rules_sha256=digest("full game"),
        outcomes=[home, dict(asset="away", outcome="Away", side="away", midpoint=0.515)],
        availability=dict(
            lineups_confirmed=False,
            teams=[dict(official=None), dict(official=dict(status="SUBMITTED"))],
        ),
    )
    key = digest([policy, model, gid])[:48]
    records = [dict(key="nba:f:" + key, value=frozen)]
    if winner:
        raw = dict(
            condition_id=frozen["condition"],
            closed=True,
            description="full game",
            tokens=[dict(token_id=side, winner=side == winner) for side in ("home", "away")],
        )
        records.append(dict(key="nba:s:" + key, value=settlement(frozen, raw)))
    return records


def test_pending_no_bets_fees_and_models_use_distinct_denominators():
    payload = pack(
        evidence("win", winner="home")
        + evidence("loss", winner="away")
        + evidence("pending")
        + evidence("pass", winner="away", selected=False)
        + evidence("other", model="injury", winner="home")
        + evidence("older-policy", policy="paper-v1", winner="home")
    )
    before = deepcopy(payload)
    result = audit(payload)
    assert payload == before
    assert len(result["models"]) == 3
    main = next(
        x for x in result["models"] if x["model_id"] == "team" and x["policy"] == "paper-v2"
    )
    bets = main["bets"]
    assert bets["settled_bets"] == 2 and bets["pending_bets"] == 1
    assert bets["settled_stake"] == 40 and bets["pending_stake"] == 20
    assert bets["wins"] == bets["losses"] == 1
    assert bets["realized_pnl"] == 0
    assert bets["fees"] == pytest.approx(0.8)
    assert bets["pnl_without_fees_same_shares"] == pytest.approx(0.8)
    assert bets["model_expected_wins"] == pytest.approx(1.4)
    assert bets["confirmed_lineup_entries"] == bets["complete_official_entries"] == 0
    assert main["scoring"]["games"] == 3  # Resolved no-bet forecast is scored too.
    assert main["scoring"]["model_log_loss"] > main["scoring"]["market_log_loss"]
    assert main["forward"]["unresolved_games"] == 1


@pytest.mark.parametrize("corruption", ["pnl", "condition", "outcome", "break_even"])
def test_valid_checksum_cannot_hide_inconsistent_economics_or_resolution(corruption):
    rows = evidence("game", winner="home")
    if corruption == "pnl":
        rows[1]["value"]["pnl"] = 40  # Gross payout must not be reported as net profit.
    elif corruption == "condition":
        rows[1]["value"]["raw"]["condition_id"] = "different-market"
    elif corruption == "outcome":
        rows[0]["value"]["selected_asset"] = "missing"
    else:
        rows[0]["value"]["outcomes"][0]["break_even"] = 0.49  # Fees omitted.
    with pytest.raises(ValueError):
        audit(pack(rows))


def test_duplicate_game_and_damaged_export_fail_closed():
    rows = evidence("game")
    duplicate = deepcopy(rows[0])
    duplicate["key"] = "nba:f:another-key"
    with pytest.raises(ValueError, match="Duplicate"):
        audit(pack(rows + [duplicate]))
    payload = pack(rows)
    payload["records"][0]["value"]["home_probability"] = 0.9
    with pytest.raises(ValueError, match="checksum"):
        audit(payload)
