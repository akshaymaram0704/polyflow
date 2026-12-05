"""Availability evidence must be causal, complete, fresh, and explicitly confirmed."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.nba import lineups
from app.nba.availability_model import live_features, name_key, role, snapshot, vector
from app.nba.sources import availability, event_slug

NOW = datetime(2026, 12, 2, 23, 40, tzinfo=UTC)
GAME = dict(
    id="test",
    at="2026-12-03T00:00:00+00:00",
    home="8",
    away="29",
    home_name="Detroit Pistons",
    away_name="Memphis Grizzlies",
)


def html(status="Expected", duplicate=False):
    lists = ""
    for side in ["visit", "home"]:
        players = "".join(
            f'<li class="lineup__player"><a title="Player {0 if duplicate else i}">P</a></li>'
            for i in range(5)
        )
        lists += (
            f'<ul class="lineup__list is-{side}">'
            f'<li class="lineup__status is-{status.lower()}">{status} Lineup</li>{players}'
            '<li class="lineup__title">MAY NOT PLAY</li><li class="lineup__player">'
            '<a title="Not A Starter">N</a></li></ul>'
        )
    return (
        '<main data-sportfull="basketball" data-gamedate="2026-12-02">'
        '<div class="lineup is-nba"><div class="lineup__time">7:00 PM ET</div>'
        '<a class="lineup__team is-home"><div class="lineup__abbr">DET</div></a>'
        '<a class="lineup__team is-visit"><div class="lineup__abbr">MEM</div></a>'
        f"{lists}</div></main>"
    )


def receipt(at=NOW):
    return dict(received_at=at.isoformat(), url=lineups.URL, sha256="test-source")


def context():
    return availability(GAME, {}, {}, {}, {})


def test_expected_lineup_never_means_confirmed_and_excludes_injury_list():
    data = lineups.parse(html(), receipt())
    result = lineups.attach(context(), GAME, data, NOW)
    assert not result["lineups_confirmed"]
    assert all(
        t["lineup_status"] == "EXPECTED" and len(t["starters"]) == 5 for t in result["teams"]
    )
    assert all("Not A Starter" not in t["starters"] for t in result["teams"])


def test_confirmation_first_observation_is_preserved_and_changed_set_gets_new_time():
    data = lineups.parse(html("Confirmed"), receipt())
    again = lineups.parse(html("Confirmed"), receipt(NOW + timedelta(seconds=60)), data)
    assert (
        again["games"][event_slug(GAME)]["teams"]["home"]["first_confirmed_at"] == NOW.isoformat()
    )
    changed = lineups.parse(
        html("Confirmed").replace("Player 4", "Replacement"),
        receipt(NOW + timedelta(seconds=90)),
        again,
    )
    assert (
        changed["games"][event_slug(GAME)]["teams"]["home"]["first_confirmed_at"] != NOW.isoformat()
    )
    assert lineups.attach(context(), GAME, changed, NOW + timedelta(seconds=90))[
        "lineups_confirmed"
    ]
    expected = lineups.parse(html(), receipt(NOW + timedelta(seconds=100)), changed)
    assert expected["games"][event_slug(GAME)]["teams"]["home"]["first_confirmed_at"] is None


@pytest.mark.parametrize(
    "problem",
    ["stale", "future", "postgame", "wrong_time", "duplicate", "expected_class", "conflict"],
)
def test_confirmation_fails_closed(problem):
    body, rec, game, ctx = html("Confirmed"), receipt(), dict(GAME), context()
    if problem == "stale":
        rec = receipt(NOW - timedelta(seconds=301))
    if problem == "future":
        rec = receipt(NOW + timedelta(seconds=1))
    if problem == "postgame":
        rec = receipt(NOW + timedelta(minutes=21))
    if problem == "wrong_time":
        game["at"] = "2026-12-03T00:30:00+00:00"
    if problem == "duplicate":
        body = html("Confirmed", duplicate=True)
    if problem == "expected_class":
        body = body.replace("is-confirmed", "is-expected")
    if problem == "conflict":
        ctx["official_source"] = {"published_at": NOW.isoformat()}
        ctx["teams"][0]["official"] = {"players": [{"name": "0, Player", "status": "Out"}]}
    assert not lineups.attach(ctx, game, lineups.parse(body, rec), NOW)["lineups_confirmed"]


def test_duplicate_game_cards_rejected():
    card = html().split(">", 1)[1].removesuffix("</main>")
    with pytest.raises(ValueError, match="Duplicate"):
        lineups.parse(html().replace("</main>", card + "</main>"), receipt())


def test_role_only_uses_prior_appearances_with_delayed_availability():
    histories = [
        dict(at=(NOW - timedelta(days=3)).isoformat(), minutes=30, points=20),
        dict(at=(NOW - timedelta(hours=47)).isoformat(), minutes=48, points=99),
        dict(at=(NOW - timedelta(days=366)).isoformat(), minutes=48, points=99),
    ]
    assert role(histories, NOW) == {"minutes": 30, "points": 20}
    x = vector(
        {
            "home": [dict(player_id="1", status="Out")],
            "away": [dict(player_id="2", status="Questionable")],
        },
        {"1": histories},
        NOW,
    )
    assert x == pytest.approx([30 / 240, 0, 0, 0, 0.2, -0.1])
    histories[1]["points"] = 10000
    assert vector({"home": [dict(player_id="1", status="Out")], "away": []}, {"1": histories}, NOW)[
        :5
    ] == pytest.approx([30 / 240, 0, 0, 0, 0.2])


def test_report_cutoff_does_not_backfill_missing_team_or_use_later_status():
    def r(team, at):
        return dict(team_id=team, report_time=at.isoformat(), player_id=team, status="Out")

    reports = [
        r("8", NOW - timedelta(minutes=10)),
        r("29", NOW - timedelta(minutes=10)),
        r("8", NOW),
    ]
    assert snapshot(reports, GAME, NOW) is None
    selected = snapshot(
        reports + [r("29", NOW + timedelta(minutes=1))], GAME, NOW - timedelta(minutes=1)
    )
    assert selected["home"][0]["report_time"] == (NOW - timedelta(minutes=10)).isoformat()
    assert snapshot(reports, GAME, NOW + timedelta(hours=7)) is None


def live_inputs():
    report = dict(
        published_at=(NOW - timedelta(minutes=15)).isoformat(),
        received_at=(NOW - timedelta(minutes=14)).isoformat(),
        sha256="official",
        teams={
            "2026-12-02:MEM@DET:8": dict(
                status="SUBMITTED", players=[dict(name="One, Player", status="Out")]
            ),
            "2026-12-02:MEM@DET:29": dict(
                status="SUBMITTED", players=[dict(name="Two, Player", status="Available")]
            ),
        },
    )
    roles = dict(
        generated_at=NOW.isoformat(),
        sources=[dict(url="/season=2027/data.parquet", received_at=NOW.isoformat())],
        names={"1": "Player One", "2": "Player Two", "3": None},
        histories={"1": [dict(at=(NOW - timedelta(days=3)).isoformat(), minutes=30, points=20)]},
    )
    return report, roles


def test_live_uses_same_features_as_training_and_records_cutoff():
    report, roles = live_inputs()
    result, inputs = live_features(GAME, context(), [report], roles, NOW)
    assert result == pytest.approx([0.125, 0, 0, 0, 0.2, 0])
    assert inputs["cutoff"] == "2026-12-02T23:30:00+00:00"
    assert name_key("Pippen Jr., Scotty") == name_key("Scotty Pippen Jr.")


def yang_inputs():
    report, roles = live_inputs()
    report["teams"]["2026-12-02:MEM@DET:8"]["players"][0]["name"] = "Yang, Hansen"
    roles["names"].pop("1")
    roles["names"]["1642905"] = "Yang Hansen"
    roles["histories"]["1642905"] = roles["histories"].pop("1")
    return report, roles


@pytest.mark.parametrize("role_name", ["Yang Hansen", "Hansen Yang"])
def test_yang_official_alias_uses_verified_player_history(role_name):
    report, roles = yang_inputs()
    roles["names"]["1642905"] = role_name
    result, inputs = live_features(GAME, context(), [report], roles, NOW)
    assert result == pytest.approx([0.125, 0, 0, 0, 0.2, 0])
    assert inputs["name_match_version"] == "nba-names-v2-verified-aliases"
    assert inputs["matched_player_names"]["home"] == [
        dict(reported_name="Yang, Hansen", role_name=role_name, player_id="1642905")
    ]


@pytest.mark.parametrize("problem", ["wrong_id", "collision", "duplicate_report"])
def test_verified_alias_rejects_wrong_identity_and_duplicate_players(problem):
    report, roles = yang_inputs()
    if problem == "wrong_id":
        roles["names"]["999"] = roles["names"].pop("1642905")
    if problem == "collision":
        roles["names"]["999"] = "Hansen Yang"
    if problem == "duplicate_report":
        report["teams"]["2026-12-02:MEM@DET:8"]["players"].append(
            dict(name="Yang Hansen", status="Out")
        )
    with pytest.raises(ValueError, match="Unmapped or ambiguous|Duplicate player"):
        live_features(GAME, context(), [report], roles, NOW)


def test_unverified_names_are_not_reversed_or_fuzzy_matched():
    report, roles = live_inputs()
    roles["names"]["1"] = "One Player"
    with pytest.raises(ValueError, match="Unmapped or ambiguous"):
        live_features(GAME, context(), [report], roles, NOW)
    assert name_key("Gary Payton II") != name_key("Gary Payton")


def test_official_yang_alias_blocks_conflicting_confirmed_starter():
    ctx = context()
    ctx["official_source"] = dict(published_at=NOW.isoformat())
    ctx["teams"][0]["official"] = dict(players=[dict(name="Yang, Hansen", status="Out")])
    body = html("Confirmed").replace("Player 0", "Yang Hansen")
    result = lineups.attach(ctx, GAME, lineups.parse(body, receipt()), NOW)
    assert not result["lineups_confirmed"]
    assert result["teams"][0]["lineup_conflicts"] == ["Yang Hansen"]


def test_two_aliases_in_one_lineup_do_not_count_as_two_players():
    body = html("Confirmed").replace("Player 0", "Yang Hansen").replace("Player 1", "Hansen Yang")
    result = lineups.attach(context(), GAME, lineups.parse(body, receipt()), NOW)
    assert not result["lineups_confirmed"]
    assert all(t["lineup_status"] == "INVALID" for t in result["teams"])


@pytest.mark.parametrize(
    "problem",
    [
        "stale_roles",
        "stale_report",
        "late_report",
        "missing_team",
        "unknown_player",
        "ambiguous_player",
        "no_current_source",
        "conflict",
    ],
)
def test_live_missing_evidence_is_unavailable_not_zero_adjustment(problem):
    report, roles = live_inputs()
    ctx = context()
    if problem == "stale_roles":
        roles["generated_at"] = (NOW - timedelta(hours=37)).isoformat()
    if problem == "stale_report":
        report["published_at"] = (NOW - timedelta(hours=2)).isoformat()
    if problem == "late_report":
        report["published_at"] = NOW.isoformat()
    if problem == "missing_team":
        report["teams"].pop("2026-12-02:MEM@DET:8")
    if problem == "unknown_player":
        roles["names"].pop("1")
    if problem == "ambiguous_player":
        roles["names"]["4"] = "Player One"
    if problem == "no_current_source":
        roles["sources"][0]["url"] = "/season=2026/data.parquet"
    if problem == "conflict":
        ctx["teams"][0]["lineup_conflicts"] = ["Player One"]
    with pytest.raises(ValueError):
        live_features(GAME, ctx, [report], roles, NOW)


def test_frozen_feature_code_still_matches_runtime_on_causal_example():
    source = Path(
        "research/results/nba-availability-20261202/frozen-availability_model.py.txt"
    ).read_text()
    namespace = {}
    exec(compile(source, "frozen_features", "exec"), namespace)
    report, roles = live_inputs()
    teams = {
        "home": [dict(player_id="1", status="Out")],
        "away": [dict(player_id="2", status="Questionable")],
    }
    assert namespace["vector"](teams, roles["histories"], NOW) == vector(
        teams, roles["histories"], NOW
    )
    artifact = json.loads(Path("app/nba/data/availability-evaluation.json").read_text())
    assert artifact["production_promotion"] is False and artifact["profitability"] is None
    assert "REUSED" in artifact["status"]


def test_public_report_slots_never_request_future_slots_and_cross_midnight():
    from app.nba.official import public_slots, published

    at = datetime(2026, 12, 3, 5, 2, tzinfo=UTC)
    slots = public_slots(at)
    assert len(slots) == 3 and len(set(slots)) == 3
    assert "2026-12-03_12_00AM" in slots[0] and "2026-12-02_11_45PM" in slots[1]
    assert all(0 <= (at - published(url)).total_seconds() < 3600 for url in slots)


@pytest.mark.parametrize("problem", ["none", "all_missing", "wrong_header", "redirect"])
def test_official_fallback_verifies_pdf_before_replacing_snapshot(monkeypatch, tmp_path, problem):
    import httpx

    from app.nba import official

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(official, "datetime", Clock)
    old = tmp_path / "official-injuries.json"
    old.write_text('{"old":"preserve"}')
    calls = []
    slot = official.public_slots(NOW)[1]

    def handler(request):
        calls.append(str(request.url))
        if str(request.url) == official.INDEX:
            return httpx.Response(403)
        if problem == "all_missing" or str(request.url) != slot:
            return httpx.Response(404)
        if problem == "redirect":
            return httpx.Response(302, headers={"location": "https://example.com/untrusted.pdf"})
        return httpx.Response(200, content=b"public PDF fixture")

    real_client = httpx.Client
    monkeypatch.setattr(
        official.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    monkeypatch.setattr(
        official,
        "parse",
        lambda raw: dict(
            published_at=(
                official.published(slot) + timedelta(minutes=15 if problem == "wrong_header" else 0)
            ).isoformat(),
            teams={"home": {}, "away": {}},
        ),
    )
    if problem == "none":
        result = official.update(tmp_path)
        assert result["refresh_status"] == "VERIFIED PUBLIC PDF SLOTS"
        assert result["published_at"] == official.published(slot).isoformat()
        assert json.loads(old.read_text())["sha256"] == result["sha256"]
        assert len(calls) == 3  # Index plus latest and previous public report slot.
    else:
        with pytest.raises((ValueError, httpx.HTTPError)):
            official.update(tmp_path)
        assert old.read_text() == '{"old":"preserve"}'
        assert len(calls) <= 5
        assert not any(url.startswith("https://example.com") for url in calls)
