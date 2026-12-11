"""Market-offset NBA challenger; confirmed inputs and versioned evidence before fitting."""

import hashlib
import json
import math
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app.nba.availability_model import _VERIFIED_NAME_IDS, live_features, name_key
from app.nba.model import timestamp
from app.nba.sources import digest

VERSION = "nba-market-confirmed-v1"
FEATURES = [
    "team_logit_minus_market_logit",
    "out_minutes",
    "doubtful_minutes",
    "questionable_minutes",
    "probable_minutes",
    "out_points",
    "unknown_role_count",
    "starter_minutes",
    "starter_points",
    "starter_minutes_change",
    "recent_absence_minutes",
]
WINDOW = (300, 900)
MIN_GAMES = 200
MIN_DATES = 30
DATA = Path(__file__).parent / "data"


def logit(p):
    if not math.isfinite(p) or not 0 < p < 1:
        raise ValueError("Invalid probability")
    return math.log(p / (1 - p))


def load():
    artifact = json.loads((DATA / "market-model.json").read_text())
    validate_artifact(artifact)
    return artifact


def current():
    """An unavailable new artifact must never stop the established paper collectors."""
    try:
        return load(), None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return None, str(exc)[:250]


def validate_artifact(artifact):
    activation = artifact.get("activation_date")
    if activation is not None and (
        not isinstance(activation, str) or date.fromisoformat(activation).isoformat() != activation
    ):
        raise ValueError("Invalid activation date")
    if (
        artifact.get("version") != VERSION
        or artifact.get("features") != FEATURES
        or artifact.get("enabled") is not False
        or not isinstance(artifact.get("trained"), bool)
        or artifact.get("feature_sha256") != hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        or artifact.get("model_id")
        != digest({k: v for k, v in artifact.items() if k != "model_id"})
    ):
        raise ValueError("Invalid market challenger artifact")
    if artifact.get("trained"):
        if any(len(artifact.get(k, [])) != len(FEATURES) for k in ["coef", "mean", "scale"]):
            raise ValueError("Market feature dimensions differ")
        numbers = [artifact["intercept"], *artifact["coef"], *artifact["mean"], *artifact["scale"]]
        if not all(math.isfinite(v) for v in numbers) or min(artifact["scale"]) <= 0:
            raise ValueError("Invalid market coefficients")


def probability(artifact, market_probability, x):
    if len(x) != len(FEATURES) or not all(math.isfinite(v) for v in x):
        raise ValueError("Invalid market feature vector")
    offset = logit(market_probability)
    if not artifact["trained"]:
        return market_probability  # Explicit market-only control, never a learned forecast.
    correction = artifact["intercept"] + sum(
        c * (v - m) / s
        for c, v, m, s in zip(artifact["coef"], x, artifact["mean"], artifact["scale"], strict=True)
    )
    z = max(-35, min(35, offset + correction))
    return 1 / (1 + math.exp(-z))


def player_role(pid, team_id, roles, cutoff):
    recent = sorted(
        [
            r
            for r in roles["histories"].get(pid, [])
            if cutoff - timedelta(days=365) <= timestamp(r["at"])
            and timestamp(r["at"]) + timedelta(hours=48) <= cutoff
        ],
        key=lambda r: r["at"],
    )[-10:]
    if not recent:
        return None
    if str(recent[-1]["team"]) != str(team_id):
        raise ValueError("Player's last verified team differs from reported team: " + pid)
    return dict(
        player_id=pid,
        name=roles["names"][pid],
        team_id=str(team_id),
        games=len(recent),
        last_game_at=recent[-1]["at"],
        minutes=sum(r["minutes"] for r in recent) / len(recent),
        points=sum(r["points"] for r in recent) / len(recent),
        last_five_minutes=sum(r["minutes"] for r in recent[-5:]) / len(recent[-5:]),
    )


def inputs(game, context, reports, roles, team_probability, outcomes, now):
    """Unknown/misaligned players or stale confirmations cannot become training rows."""
    if now >= timestamp(game["at"]):
        raise ValueError("Game has started")
    source = context.get("lineup_source", {})
    if (
        not context.get("lineups_confirmed")
        or not source.get("received_at")
        or not 0 <= (now - timestamp(source["received_at"])).total_seconds() <= 120
    ):
        raise ValueError("Both starting lineups must be confirmed within two minutes")
    extra, evidence = live_features(game, context, reports, roles, now, cutoff_minutes=0)
    official = evidence["official_source"]
    if (context.get("official_source") or {}).get("sha256") != official["sha256"]:
        raise ValueError("Lineup checks and injury features reference different official reports")
    if not 0 <= (now - timestamp(official["published_at"])).total_seconds() <= 1800:
        raise ValueError("Official injury report is older than 30 minutes")
    if len(outcomes) != 2 or {o["side"] for o in outcomes} != {"home", "away"}:
        raise ValueError("Fresh paired market odds required")
    if any(not 0 <= (now - timestamp(o["quoted_at"])).total_seconds() <= 10 for o in outcomes):
        raise ValueError("Market quote expired")
    home = next(o for o in outcomes if o["side"] == "home")
    q = home["midpoint"] / sum(o["midpoint"] for o in outcomes)
    names = {}
    for pid, name in roles["names"].items():
        names.setdefault(name_key(name), []).append(pid)
    starter_minutes = starter_points = minutes_change = recent_absences = 0.0
    starters, absences, all_ids = {}, {}, set()
    for team, side, sign in zip(context["teams"], ["away", "home"], [-1, 1], strict=True):
        if team.get("lineup_status") != "PROVIDER CONFIRMED" or team.get("lineup_conflicts"):
            raise ValueError("Lineup confirmation conflicts with official availability")
        first = team.get("first_confirmed_at")
        if not first or not timestamp(first) <= now < timestamp(game["at"]):
            raise ValueError("Missing pregame confirmation timestamp")
        listed = team.get("starters", [])
        if len(listed) != 5 or len({name_key(n) for n in listed}) != 5:
            raise ValueError("Five distinct starters required")
        starters[side], absences[side] = [], []
        for name in listed:
            key = name_key(name)
            matches = names.get(key, [])
            if len(matches) != 1 or (
                key in _VERIFIED_NAME_IDS and matches[0] != _VERIFIED_NAME_IDS[key]
            ):
                raise ValueError("Unmapped or ambiguous starter: " + name)
            pid = matches[0]
            if pid in all_ids:
                raise ValueError("Starter appears on both teams")
            all_ids.add(pid)
            prior = player_role(pid, game[side], roles, now)
            if prior is None:
                raise ValueError("Starter has no verified prior role: " + name)
            starters[side].append(prior)
            starter_minutes += sign * prior["minutes"] / 240
            starter_points += sign * prior["points"] / 100
            minutes_change += sign * (prior["last_five_minutes"] - prior["minutes"]) / 240
        statuses = {name_key(p["name"]): p["status"] for p in team["official"]["players"]}
        for matched in evidence["matched_player_names"][side]:
            pid = matched["player_id"]
            status = statuses[name_key(matched["reported_name"])]
            prior = player_role(pid, game[side], roles, now)
            absences[side].append(dict(player_id=pid, status=status, prior_role=prior))
            if status == "Out" and prior:
                days = (now - timestamp(prior["last_game_at"])).total_seconds() / 86400
                recent_absences += sign * prior["minutes"] / 240 * math.exp(-days / 14)
    x = [
        logit(team_probability) - logit(q),
        *extra,
        starter_minutes,
        starter_points,
        minutes_change,
        recent_absences,
    ]
    if len(x) != len(FEATURES) or not all(math.isfinite(v) for v in x):
        raise ValueError("Invalid player/market feature vector")
    return dict(
        version=VERSION,
        features=FEATURES,
        x=x,
        market_home_probability=q,
        team_home_probability=team_probability,
        as_of=now.isoformat(),
        lineup_source=source,
        official_source=official,
        role_sources=evidence["role_sources"],
        roles_generated_at=evidence["roles_generated_at"],
        name_match_version=evidence["name_match_version"],
        starters=starters,
        availability=absences,
        note="Prior minutes/scoring are role proxies, not causal player impact; 48h result lag.",
    )


def summary(artifact, observations, settlements, error=None):
    if artifact is None:
        return dict(
            status="UNAVAILABLE",
            trained=False,
            frozen_games=0,
            resolved_games=0,
            resolved_dates=0,
            minimum_games=MIN_GAMES,
            minimum_dates=MIN_DATES,
            promotion_enabled=False,
            note="New experiment unavailable: " + str(error),
        )
    rows = {k: r for k, r in observations.items() if r["model_id"] == artifact["model_id"]}
    resolved = [r for k, r in rows.items() if k in settlements]
    dates = {
        timestamp(r["game"]["at"]).astimezone(ZoneInfo("America/New_York")).date().isoformat()
        for r in resolved
    }
    return dict(
        model_id=artifact["model_id"],
        status="PAPER TEST ONLY" if artifact["trained"] else "COLLECTING TRAINING DATA",
        trained=artifact["trained"],
        activation_date=artifact["activation_date"],
        frozen_games=len(rows),
        resolved_games=len(resolved),
        resolved_dates=len(dates),
        minimum_games=MIN_GAMES,
        minimum_dates=MIN_DATES,
        window_minutes=[5, 15],
        promotion_enabled=False,
        note="Separate experiment; existing $20 models unchanged. No learned picks until fitted.",
    )
