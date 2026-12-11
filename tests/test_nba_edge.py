"""Wrong-market, leakage, stale-price, cost and settlement regression checks."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.copying.simulator import FeeSchedule
from app.nba.edge import compare, freeze_candidate, settlement
from app.nba.model import features, probability
from app.nba.sources import availability, digest, event_slug, match_market

NOW = datetime(2026, 12, 2, 23, 40, tzinfo=UTC)


def game():
    return dict(
        id="test-game",
        at="2026-12-03T00:00:00+00:00",
        home="8",
        away="29",
        home_name="Detroit Pistons",
        away_name="Memphis Grizzlies",
        home_outcome="Pistons",
        away_outcome="Grizzlies",
        state="pre",
    )


def event():
    slug = event_slug(game())
    return dict(
        slug=slug,
        startTime=game()["at"],
        sport={"sport": "nba"},
        teams=[
            {"ordering": "home", "abbreviation": "det"},
            {"ordering": "away", "abbreviation": "mem"},
        ],
        markets=[
            dict(
                slug=slug,
                sportsMarketType="moneyline",
                conditionId="condition",
                outcomes='["Grizzlies","Pistons"]',
                clobTokenIds='["away","home"]',
                active=True,
                closed=False,
                description="Includes overtime. Cancelled games settle 50-50.",
                gameStartTime=game()["at"],
            )
        ],
    )


def book(now=NOW):
    return dict(
        timestamp=now.timestamp() * 1000,
        verified_at=now.isoformat(),
        verification_source="official_clob_rest",
        bids=[{"price": ".39", "size": "1000"}],
        asks=[{"price": ".40", "size": "1000"}],
        min_order_size=5,
    )


def row():
    outcomes = [
        dict(asset=side, side=side, **compare(p, book(), FeeSchedule(0.05), NOW))
        for side, p in [("home", 0.6), ("away", 0.4)]
    ]
    return dict(
        game=game(),
        model_id="model",
        condition="condition",
        home_probability=0.6,
        rules_sha256=digest("rules"),
        availability={},
        outcomes=outcomes,
    )


def test_matching_uses_eastern_date_and_exact_contract():
    assert event_slug(game()) == "nba-mem-det-2026-12-02"
    matched = match_market(game(), event())
    assert matched["tokens"] == ["away", "home"]
    for field, value in [
        ("sportsMarketType", "spreads"),
        ("outcomes", '["Yes","No"]'),
        ("clobTokenIds", '["same","same"]'),
        ("gameStartTime", "2026-12-03T01:00:00Z"),
    ]:
        bad = event()
        bad["markets"][0][field] = value
        with pytest.raises(ValueError):
            match_market(game(), bad)
    bad = event()
    bad["teams"][0]["ordering"] = "away"
    with pytest.raises(ValueError):
        match_market(game(), bad)
    bad = event()
    bad["startTime"] = "2026-12-03T01:00:00Z"
    with pytest.raises(ValueError):
        match_market(game(), bad)


def test_fees_can_remove_an_apparent_edge_and_fill_budget_includes_costs():
    x = compare(0.435, book(), FeeSchedule(0.05), NOW)
    assert x["break_even"] > 0.412
    assert 0.435 - 0.4 > 0.03 and not x["cost_qualified"]
    assert 19.999999 < x["cost"] <= 20
    assert x["conditional_profit"] == pytest.approx(0.435 * x["fill"]["shares"] - x["cost"])
    assert x["fee"]["rate"] == 0.05


@pytest.mark.parametrize("problem", ["stale", "future", "crossed", "thin", "minimum", "nan"])
def test_bad_execution_never_qualifies(problem):
    b = book()
    if problem == "stale":
        b["verified_at"] = (NOW - timedelta(seconds=11)).isoformat()
        b["timestamp"] = (NOW - timedelta(seconds=11)).timestamp() * 1000
    if problem == "future":
        b["verified_at"] = (NOW + timedelta(seconds=1)).isoformat()
    if problem == "crossed":
        b["bids"][0]["price"] = ".41"
    if problem == "thin":
        b["asks"][0]["size"] = "1"
    if problem == "minimum":
        b["min_order_size"] = 1000
    if problem == "nan":
        b["asks"].append({"price": ".5", "size": "nan"})
    assert not compare(0.6, b, FeeSchedule(0.05), NOW)["cost_qualified"]


def test_freeze_window_one_side_and_official_settlement():
    r = row()
    f = freeze_candidate(r, NOW)
    assert f["selected_asset"] == "home" and not f["recommendation"]
    assert freeze_candidate(r, NOW - timedelta(hours=1)) is None
    assert freeze_candidate(r, NOW + timedelta(minutes=30)) is None
    resolved = {
        "condition_id": "condition",
        "description": "rules",
        "closed": True,
        "tokens": [{"token_id": "home", "winner": True}, {"token_id": "away", "winner": False}],
    }
    result = settlement(f, resolved)
    assert result["pnl"] == pytest.approx(
        f["outcomes"][0]["fill"]["shares"] - f["outcomes"][0]["cost"]
    )
    resolved["closed"] = False
    assert settlement(f, resolved) is None
    resolved["closed"] = True
    resolved["tokens"][1]["winner"] = True
    assert settlement(f, resolved) is None
    resolved["tokens"][1]["winner"] = False
    resolved["condition_id"] = "wrong"
    assert settlement(f, resolved) is None


def test_unknown_roster_is_not_healthy_or_confirmed():
    x = availability(game(), {"injuries": []}, {}, {"boxscore": {"teams": []}}, {})
    assert all(
        t["injury_status"] == "UNKNOWN" and t["lineup_status"] == "UNAVAILABLE" for t in x["teams"]
    )


def test_results_cannot_change_features_before_48_hours():
    first = {
        **game(),
        "id": "first",
        "at": "2026-11-01T00:00:00Z",
        "target": 1,
        "home_score": 120,
        "away_score": 80,
    }
    second = {**game(), "at": "2026-11-02T00:00:00Z"}
    altered = {**first, "target": 0, "home_score": 80, "away_score": 120}
    assert features([first, second])[1] == features([altered, second])[1]
    third = {**second, "at": "2026-11-04T00:00:00Z"}
    assert features([first, third])[1]["x"] != features([altered, third])[1]["x"]
    later = {**first, "id": "later", "at": "2026-12-03T00:00:00Z"}
    assert features([first, second]) == features([first, second, later])[:2]


def test_portable_model_matches_frozen_feature_implementation():
    # Formatting/lint cleanup cannot silently change the frozen experiment's features.
    root = Path(__file__).resolve().parents[1]
    source = (root / "research/results/nba-current-20261202/frozen-model.py.txt").read_text()
    scope = {}
    exec(compile(source, "frozen-feature-source", "exec"), scope)
    history = json.loads((root / "app/nba/data/history.json").read_text())
    assert features(history) == scope["features"](history)
    model = json.loads((root / "app/nba/data/model.json").read_text())
    assert 0 < probability(model, [0, 0, 0]) < 1


async def test_dashboard_endpoint_has_no_actionable_recommendations(client):
    response = await client.get("/product/alpha/nba")
    assert response.status_code == 200
    data = response.json()
    assert data["recommendations"] == [] and data["promotion_enabled"] is False
    assert data["evaluation"]["challenger"]["games"] == 302


async def test_collection_matches_both_sides_and_never_rewrites_frozen_game(monkeypatch, tmp_path):
    from app.db.evidence import DataState
    from app.db.session import SessionLocal
    from app.nba import service
    from app.nba.sources import ESPN

    receipt = {"received_at": NOW.isoformat(), "url": ESPN, "sha256": "source"}
    g = game()
    competition = dict(
        date=g["at"],
        neutralSite=False,
        status={"type": {"completed": False, "state": "pre"}},
        competitors=[
            {
                "homeAway": side,
                "team": {
                    "id": g[side],
                    "displayName": g[side + "_name"],
                    "name": g[side + "_outcome"],
                },
            }
            for side in ["home", "away"]
        ],
    )
    scoreboard = {
        "events": [
            dict(
                id=g["id"],
                season={"type": 2},
                competitions=[competition],
                status=competition["status"],
            )
        ]
    }

    class FakeSources:
        async def get(self, http, url, **kwargs):
            if url.endswith("/scoreboard"):
                return scoreboard, receipt
            if url.endswith("/injuries"):
                return {"injuries": []}, receipt
            if url.endswith("/summary"):
                return {}, receipt
            if url.endswith("/events"):
                return [event()], receipt
            raise AssertionError(url)

    class FakeClient:
        async def get_resolution(self, condition):
            return dict(
                condition_id=condition,
                closed=False,
                active=True,
                accepting_orders=True,
                minimum_order_size=5,
                description=event()["markets"][0]["description"],
                tokens=[{"token_id": t} for t in ["away", "home"]],
            )

        async def get_fee_info(self, condition):
            return dict(
                c=condition, t=[{"t": t} for t in ["away", "home"]], ao=True, fd={"r": 0.05, "e": 1}
            )

        async def get_books(self, tokens):
            return [{**book(), "asset_id": t, "market": "condition"} for t in tokens]

    monkeypatch.setattr(service, "_source", FakeSources())
    monkeypatch.setattr(service, "get_client", lambda: FakeClient())
    monkeypatch.setattr(service, "utcnow", lambda: NOW)
    monkeypatch.setattr(service.settings, "nba_archive_dir", str(tmp_path))
    await service.collect()
    async with SessionLocal() as s:
        board = (await s.get(DataState, "nba:board")).value
        assert len(board["games"][0]["outcomes"]) == 2
        assert "error" not in board["games"][0]
        from app.api.routes import alpha

        monkeypatch.setattr(alpha, "utcnow", lambda: NOW)
        paper = await alpha.paper_markets(s)
        assert {"home", "away"} <= {item["asset"] for item in paper["items"]}
        key = service.bankroll.journal_key(board["model_id"], "test-game")
        first = (await s.get(DataState, key)).value
    monkeypatch.setattr(service, "utcnow", lambda: NOW + timedelta(seconds=1))
    monkeypatch.setattr(
        service, "live_features", lambda *args: ([0.0] * 6, {"cutoff": NOW.isoformat()})
    )
    await service.collect()
    async with SessionLocal() as s:
        assert (await s.get(DataState, key)).value == first
        updated = (await s.get(DataState, "nba:board")).value
        challenger_key = service.bankroll.journal_key(updated["challenger_model_id"], "test-game")
        challenger = (await s.get(DataState, challenger_key)).value
        assert challenger["model_id"] != first["model_id"]
        assert len(challenger["outcomes"]) == 2 and not challenger["recommendation"]
        assert challenger["outcomes"][0]["fee"] == first["outcomes"][0]["fee"]
    monkeypatch.setattr(
        service, "live_features", lambda *args: ([1.0] * 6, {"cutoff": NOW.isoformat()})
    )
    await service.collect()
    async with SessionLocal() as s:
        assert (await s.get(DataState, challenger_key)).value == challenger

    # The later confirmed-input cohort freezes independently and cannot rewrite either control.
    later = NOW + timedelta(minutes=10)
    artifact = service.market_model.load()
    monkeypatch.setattr(
        service.market_model,
        "current",
        lambda: ({**artifact, "activation_date": "2026-12-02"}, None),
    )
    monkeypatch.setattr(service, "utcnow", lambda: later)
    monkeypatch.setattr(
        service.market_model,
        "inputs",
        lambda *args: dict(
            version=service.market_model.VERSION,
            features=service.market_model.FEATURES,
            x=[0.0] * 11,
            market_home_probability=0.5,
            as_of=later.isoformat(),
        ),
    )

    async def later_books(self, tokens):
        return [{**book(later), "asset_id": t, "market": "condition"} for t in tokens]

    monkeypatch.setattr(FakeClient, "get_books", later_books)
    await service.collect()
    async with SessionLocal() as s:
        market_key = service.bankroll.journal_key(artifact["model_id"], "test-game")
        market = (await s.get(DataState, market_key)).value
        assert market["selected_asset"] is None and "not fitted" in market["no_bet_reason"]
        assert market["sources"]["market_inputs"]["x"] == [0.0] * 11
        assert (await s.get(DataState, key)).value == first
        assert (await s.get(DataState, challenger_key)).value == challenger
        view = await service.view(s)
        assert view["market_challenger"]["frozen_games"] == 1
        assert view["overall"][-1]["bets"] == 0


def test_forward_summary_separates_unresolved_games():
    from app.nba.edge import forward_summary

    f = freeze_candidate(row(), NOW)
    result = {"home_won": True, "market_home_probability": 0.5, "pnl": 1, "cost": 10}
    summary = forward_summary({"one": f, "two": f}, {"one": result})
    assert summary["settled_games"] == 1 and summary["unresolved_games"] == 1
    assert summary["pnl"] == 1 and summary["date_block_intervals"] is None


def test_injury_report_is_bound_to_game_date_and_opponent():
    wrong = {
        "teams": {
            "2026-12-03:MEM@DET:29": {"status": "SUBMITTED", "players": []},
            "2026-12-02:MEM@PHI:29": {"status": "SUBMITTED", "players": []},
        }
    }
    x = availability(game(), {"injuries": []}, {}, {}, {}, wrong)
    assert x["teams"][0]["official"] is None
    correct = {"teams": {"2026-12-02:MEM@DET:29": {"status": "NOT SUBMITTED", "players": []}}}
    x = availability(game(), {"injuries": []}, {}, {}, {}, correct)
    assert x["teams"][0]["official"]["status"] == "NOT SUBMITTED"


@pytest.mark.parametrize("field", ["bid", "ask", "fee"])
def test_nonfinite_price_or_fee_cannot_enter_dashboard_json(field):
    b = book()
    fee = FeeSchedule(0.05)
    if field == "bid":
        b["bids"][0]["price"] = "nan"
    if field == "ask":
        b["asks"][0]["price"] = "inf"
    if field == "fee":
        fee = FeeSchedule(float("nan"))
    with pytest.raises(ValueError):
        compare(0.6, b, fee, NOW)
