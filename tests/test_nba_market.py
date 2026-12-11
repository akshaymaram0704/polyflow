from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from app.nba import bankroll, nightly
from app.nba import market_model as mm
from app.nba.availability_model import live_features
from app.nba.edge import freeze_candidate, settlement
from app.nba.journal import pack
from app.nba.sources import digest
from research.nba_market import dataset, fit, train

NOW = datetime(2026, 12, 12, 0, 50, tzinfo=UTC)


def case():
    game = dict(
        id="g",
        at=(NOW + timedelta(minutes=10)).isoformat(),
        home="8",
        away="29",
        home_name="Detroit Pistons",
        away_name="Memphis Grizzlies",
    )
    role_source = dict(
        url="https://example.org/season=2027/data.parquet", received_at=NOW.isoformat()
    )
    roles = dict(generated_at=NOW.isoformat(), sources=[role_source], names={}, histories={})
    teams, official_teams = [], {}
    for side, team in [("away", "29"), ("home", "8")]:
        starters = []
        for i in range(5):
            pid = f"{side}{i}"
            roles["names"][pid] = pid
            roles["histories"][pid] = [
                dict(at=(NOW - timedelta(days=3)).isoformat(), team=team, minutes=30, points=18)
            ]
            starters.append(pid)
        injury = [dict(name=f"{side}injured", status="Out")]
        pid = f"{side}injured"
        roles["names"][pid] = pid
        roles["histories"][pid] = [
            dict(at=(NOW - timedelta(days=4)).isoformat(), team=team, minutes=20, points=12)
        ]
        official_team = dict(status="SUBMITTED", players=injury)
        official_teams[f"2026-12-11:MEM@DET:{team}"] = official_team
        teams.append(
            dict(
                starters=starters,
                lineup_status="PROVIDER CONFIRMED",
                lineup_conflicts=[],
                first_confirmed_at=(NOW - timedelta(minutes=2)).isoformat(),
                official=official_team,
            )
        )
    report = dict(
        published_at=(NOW - timedelta(minutes=5)).isoformat(),
        received_at=NOW.isoformat(),
        sha256="official",
        teams=official_teams,
    )
    context = dict(
        teams=teams,
        lineups_confirmed=True,
        lineup_source=dict(received_at=NOW.isoformat()),
        official_source=report,
    )
    outcomes = [
        dict(
            asset=s,
            outcome=s,
            side=s,
            bid=0.49,
            ask=0.51,
            midpoint=0.5,
            quoted_at=NOW.isoformat(),
            cost_qualified=False,
        )
        for s in ["home", "away"]
    ]
    return game, context, [report], roles, 0.6, outcomes, NOW


def frozen_case():
    args = case()
    inputs = mm.inputs(*args)
    row = dict(
        game=args[0],
        availability=args[1],
        model_id=mm.load()["model_id"],
        home_probability=0.5,
        outcomes=args[5],
        condition="condition",
        rules_sha256=digest("rules"),
        sources=dict(market_inputs=inputs),
    )
    frozen = freeze_candidate(row, NOW, window=mm.WINDOW)
    raw = dict(
        condition_id="condition",
        closed=True,
        description="rules",
        tokens=[dict(token_id="home", winner=True), dict(token_id="away", winner=False)],
    )
    result = settlement(frozen, raw)
    result["observed_at"] = (NOW + timedelta(hours=3)).isoformat()
    return frozen, result


def test_new_inputs_use_current_reports_without_changing_old_thirty_minute_cutoff():
    args = case()
    with pytest.raises(ValueError, match="cutoff"):
        live_features(args[0], args[1], args[2], args[3], NOW)
    result = mm.inputs(*args)
    assert result["features"] == mm.FEATURES
    assert len(result["x"]) == 11
    assert result["market_home_probability"] == 0.5
    assert result["x"][0] == pytest.approx(mm.logit(0.6))
    assert result["x"][1:] == pytest.approx([0] * 10)  # Identical paired roles cancel.
    assert len(result["starters"]["home"]) == len(result["starters"]["away"]) == 5
    assert result["availability"]["home"][0]["prior_role"]["player_id"] == "homeinjured"


@pytest.mark.parametrize(
    "problem",
    [
        "expected",
        "stale",
        "future",
        "unknown",
        "team",
        "duplicate",
        "out",
        "old_report",
        "mixed_report",
    ],
)
def test_bad_player_evidence_never_creates_a_training_row(problem):
    args = list(case())
    ctx = args[1]
    roles = args[3]
    if problem == "expected":
        ctx["lineups_confirmed"] = False
    if problem == "stale":
        ctx["lineup_source"]["received_at"] = (NOW - timedelta(seconds=121)).isoformat()
    if problem == "future":
        ctx["teams"][0]["first_confirmed_at"] = (NOW + timedelta(seconds=1)).isoformat()
    if problem == "unknown":
        ctx["teams"][0]["starters"][0] = "Unknown"
    if problem == "team":
        roles["histories"]["away0"][0]["team"] = "8"
    if problem == "duplicate":
        ctx["teams"][0]["starters"][1] = "away0"
    if problem == "out":
        ctx["teams"][0]["lineup_conflicts"] = ["away0"]
    if problem == "old_report":
        args[2][0]["published_at"] = (NOW - timedelta(minutes=31)).isoformat()
    if problem == "mixed_report":
        ctx["official_source"] = {"sha256": "different"}
    with pytest.raises(ValueError):
        mm.inputs(*args)


def test_new_window_and_market_control_do_not_create_bets_or_mix_bankrolls():
    frozen, result = frozen_case()
    assert frozen["selected_asset"] is None
    assert freeze_candidate({**frozen, "outcomes": case()[5]}, NOW) is None
    model = mm.load()
    assert not model["trained"] and mm.probability(model, 0.5, [0] * 11) == 0.5
    key = bankroll.journal_key(model["model_id"], "g")
    observations = {key: frozen}
    settlements = {key: result}
    assert bankroll.balance(observations, settlements, "existing-model")["available_cash"] == 300
    assert bankroll.balance(observations, settlements, model["model_id"])["pending_cost"] == 0
    data = pack(
        [dict(key=key, value=frozen), dict(key=key.replace("nba:f:", "nba:s:"), value=result)]
    )
    rows = dataset(data)
    assert len(rows) == 1 and rows[0]["y"] == 1
    report, fitted = train(data, model)
    assert fitted is None and report["eligible_games"] == 1
    assert report["status"] == "INSUFFICIENT CONFIRMED FORWARD DATA"
    old = deepcopy(frozen)
    old["sources"] = {}
    report, fitted = train(pack([dict(key="nba:f:old", value=old)]), model)
    assert report["eligible_games"] == 0 and fitted is None


def test_offset_training_and_portable_prediction_agree_on_a_known_signal():
    # Synthetic diagnostic only; never used in real reports or live training.
    rows = [dict(x=[v] + [0] * 10, q=0.5, y=int(v > 0)) for _ in range(60) for v in [-1, 1]]
    model = fit(rows)
    assert mm.probability(model, 0.5, [1] + [0] * 10) > 0.5
    assert mm.probability(model, 0.5, [-1] + [0] * 10) < 0.5
    assert mm.probability(
        {**model, "coef": [0] * 11, "intercept": 0}, 0.3, [0] * 11
    ) == pytest.approx(0.3)


def test_training_rejects_duplicate_games_and_late_features():
    frozen, result = frozen_case()
    records = [dict(key="nba:f:one", value=frozen), dict(key="nba:s:one", value=result)]
    altered = deepcopy(frozen)
    altered["model_id"] = "another"
    with pytest.raises(ValueError, match="Duplicate"):
        dataset(pack(records + [dict(key="nba:f:two", value=altered)]))
    frozen["sources"]["market_inputs"]["as_of"] = (NOW + timedelta(seconds=1)).isoformat()
    with pytest.raises(ValueError, match="cutoff"):
        dataset(pack(records))


def test_later_window_is_reported_as_waiting_until_its_own_deadline():
    game = case()[0]
    model = dict(id="market", key="market", label="Market", window_seconds=[300, 900])
    report = nightly.report("2026-12-11", dict(games={"g": dict(game=game)}), {}, {}, [model], NOW)
    assert report["models"][0]["games"][0]["status"] == "WAITING FOR LOCK"
    report = nightly.report(
        "2026-12-11",
        dict(games={"g": dict(game=game)}),
        {},
        {},
        [model],
        NOW + timedelta(minutes=6),
    )
    assert report["models"][0]["games"][0]["status"] == "MISSED SNAPSHOT"


def test_new_artifact_failure_isolated_from_existing_collectors(monkeypatch):
    monkeypatch.setattr(mm, "load", lambda: (_ for _ in ()).throw(ValueError("wrong code hash")))
    artifact, error = mm.current()
    assert artifact is None
    assert mm.summary(artifact, {}, {}, error)["status"] == "UNAVAILABLE"


def test_training_holds_out_dates_and_never_auto_activates(monkeypatch):
    import research.nba_market as trainer

    start = datetime(2026, 1, 1, tzinfo=UTC)
    rows = []
    for day in range(40):
        for game in range(5):
            at = start + timedelta(days=day, minutes=game)
            value = 1 if game % 2 else -1
            rows.append(
                dict(
                    day=at.date().isoformat(),
                    at=at.isoformat(),
                    frozen_at=(at - timedelta(minutes=10)).isoformat(),
                    observed_at=(at + timedelta(hours=3)).isoformat(),
                    x=[value] + [0] * 10,
                    q=0.5,
                    y=int(value > 0),
                )
            )
    # A delayed label cannot enter training merely because its game predates validation.
    rows[0]["observed_at"] = (start + timedelta(days=31)).isoformat()
    monkeypatch.setattr(trainer, "dataset", lambda _: rows)
    report, artifact = trainer.train({"sha256": "synthetic-test-only"}, mm.load())
    assert report["training_games"] == 149
    assert report["validation"]["games"] == 50
    assert artifact["enabled"] is False and artifact["activation_date"] is None
    assert artifact["model_id"] != mm.load()["model_id"]
    rows[:] = rows[:100]
    report, artifact = trainer.train({"sha256": "synthetic-test-only"}, mm.load())
    assert artifact is None
