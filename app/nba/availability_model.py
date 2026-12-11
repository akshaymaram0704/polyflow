"""Shared historical/live availability features, with explicit observation cutoffs."""

import unicodedata
from datetime import timedelta

from app.nba.model import timestamp

FEATURES = [
    "out_minutes",
    "doubtful_minutes",
    "questionable_minutes",
    "probable_minutes",
    "out_points",
    "unknown_role_count",
]
STATUSES = ("Out", "Doubtful", "Questionable", "Probable", "Available")
NAME_MATCH_VERSION = "nba-names-v2-verified-aliases"
# NBA profile /player/1642905/yang-hansen and official PDFs using "Yang, Hansen".
# Explicit identity exceptions only: never reverse arbitrary unpunctuated names.
_NAME_ALIASES = {"hansenyang": "yanghansen"}
_VERIFIED_NAME_IDS = {"yanghansen": "1642905"}


def name_key(name):
    # Official NBA PDFs use Last, First. Never fuzzy-match different people.
    if "," in name:
        last, first = name.split(",", 1)
        name = first + " " + last
    key = "".join(c for c in unicodedata.normalize("NFKD", name).lower() if c.isalnum())
    return _NAME_ALIASES.get(key, key)


def role(history, cutoff):
    eligible = [
        r
        for r in history
        if cutoff - timedelta(days=365) <= timestamp(r["at"])
        and timestamp(r["at"]) + timedelta(hours=48) <= cutoff
    ]
    recent = sorted(eligible, key=lambda r: r["at"])[-10:]
    if not recent:
        return None
    return {k: sum(r[k] for r in recent) / len(recent) for k in ("minutes", "points")}


def vector(teams, histories, cutoff):
    """Team entries must be explicit complete snapshots, not inferred missing lists."""
    result = [0.0] * len(FEATURES)
    for side, sign in [("home", 1), ("away", -1)]:
        seen = set()
        for player in teams[side]:
            pid, status = player["player_id"], player["status"]
            if pid in seen or status not in STATUSES:
                raise ValueError("Duplicate player or unknown availability status")
            seen.add(pid)
            if status == "Available":
                continue
            prior = role(histories.get(pid, []), cutoff)
            if prior is None:
                result[5] += sign / 10
                continue
            result[STATUSES.index(status)] += sign * prior["minutes"] / 240
            if status == "Out":
                result[4] += sign * prior["points"] / 100
    return result


def snapshot(reports, game, cutoff):
    times = [
        timestamp(r["report_time"])
        for r in reports
        if cutoff - timedelta(hours=6) <= timestamp(r["report_time"]) <= cutoff
    ]
    if not times:
        return None
    latest = max(times)
    selected = [r for r in reports if timestamp(r["report_time"]) == latest]
    teams = {s: [r for r in selected if r["team_id"] == game[s]] for s in ("home", "away")}
    if not all(teams.values()):
        return None
    return teams


def live_features(game, context, reports, roles, now, *, cutoff_minutes=30):
    """Fail closed on unobserved, stale, ambiguous, or incomplete live inputs."""
    from zoneinfo import ZoneInfo

    from app.nba.sources import ALIASES

    if not roles or not 0 <= (now - timestamp(roles["generated_at"])).total_seconds() <= 36 * 3600:
        raise ValueError("Player-role dataset missing or older than 36 hours")
    current_sources = [
        r
        for r in roles.get("sources", [])
        if f"/season={now.year + (now.month >= 10)}/" in r["url"]
    ]
    if not current_sources or any(
        not 0 <= (now - timestamp(r["received_at"])).total_seconds() <= 36 * 3600
        or (
            r.get("upstream_updated_at")
            and not 0 <= (now - timestamp(r["upstream_updated_at"])).total_seconds() <= 36 * 3600
        )
        for r in current_sources
    ):
        raise ValueError("Current-season role source is stale")
    cutoff = min(now, timestamp(game["at"]) - timedelta(minutes=cutoff_minutes))
    usable = [
        r
        for r in reports
        if r.get("received_at")
        and timestamp(r["received_at"]) <= now
        and cutoff - timedelta(hours=6) <= timestamp(r["published_at"]) <= cutoff
        and 0 <= (now - timestamp(r["published_at"])).total_seconds() <= 3600
    ]
    if not usable:
        raise ValueError("No fresh official injury report published before the forecast cutoff")
    report = max(usable, key=lambda r: (r["published_at"], r["received_at"]))
    day = timestamp(game["at"]).astimezone(ZoneInfo("America/New_York")).date()
    matchup = f"{ALIASES[int(game['away'])]}@{ALIASES[int(game['home'])]}".upper()
    names = {}
    for pid, name in roles["names"].items():
        if name:
            names.setdefault(name_key(name), []).append(pid)
    selected, matched_names = {}, {}
    for side in ("home", "away"):
        team = report["teams"].get(f"{day}:{matchup}:{game[side]}")
        if not team or team["status"] != "SUBMITTED":
            raise ValueError("Official injury reports are incomplete")
        selected[side] = []
        matched_names[side] = []
        for p in team["players"]:
            key = name_key(p["name"])
            matches = names.get(key, [])
            if len(matches) != 1 or (
                key in _VERIFIED_NAME_IDS and matches[0] != _VERIFIED_NAME_IDS[key]
            ):
                raise ValueError("Unmapped or ambiguous official player: " + p["name"])
            selected[side].append(dict(player_id=matches[0], status=p["status"]))
            matched_names[side].append(
                dict(
                    reported_name=p["name"],
                    role_name=roles["names"][matches[0]],
                    player_id=matches[0],
                )
            )
    if any(t.get("lineup_conflicts") for t in context.get("teams", [])):
        raise ValueError("Projected/confirmed starters conflict with the fresh official report")
    return vector(selected, roles["histories"], cutoff), {
        "cutoff": cutoff.isoformat(),
        "official_source": {k: v for k, v in report.items() if k != "teams"},
        "roles_generated_at": roles["generated_at"],
        "role_sources": roles["sources"],
        "name_match_version": NAME_MATCH_VERSION,
        "matched_player_names": matched_names,
    }
