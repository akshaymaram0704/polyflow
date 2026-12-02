"""Public NBA source snapshots; missing evidence never means a healthy lineup."""

import gzip
import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.nba.model import timestamp

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
# Verified franchise IDs, not provider team IDs in Gamma's separate namespace.
ALIASES = dict(
    enumerate(
        (
            "atl bos nop chi cle dal den det gsw hou ind lac lal mia mil min bkn nyk orl "
            "phi phx por sac sas okc uta was tor mem cha"
        ).split(),
        1,
    )
)


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class Sources:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.cache = {}

    async def get_text(self, client, url, *, ttl=0):
        return await self.get(client, url, ttl=ttl, text=True)

    async def get(self, client, url, *, params=None, ttl=0, text=False):
        key = digest([url, params, text])
        now = datetime.now(UTC)
        cached = self.cache.get(key)
        if cached and (now - timestamp(cached[1]["received_at"])).total_seconds() < ttl:
            return cached
        if shutil.disk_usage(self.root).free < 1024**3:
            raise ValueError("NBA archive disk space below 1 GiB; collection paused")
        response = await client.get(url, params=params, timeout=15)
        response.raise_for_status()
        raw = response.content
        fingerprint = hashlib.sha256(raw).hexdigest()
        path = self.root / (fingerprint + (".html.gz" if text else ".json.gz"))
        if not path.exists():
            path.write_bytes(gzip.compress(raw))
        receipt = dict(
            url=str(response.url), received_at=datetime.now(UTC).isoformat(), sha256=fingerprint
        )
        data = response.text if text else response.json()
        self.cache[key] = data, receipt
        with (self.root / "receipts.jsonl").open("a") as stream:
            stream.write(json.dumps(receipt) + "\n")
        return data, receipt


def games(payload, *, completed=None):
    result = []
    events = payload.get("events")
    if not isinstance(events, list) or len(events) >= 1000:
        raise ValueError("NBA scoreboard missing or potentially truncated")
    for event in events:
        try:
            comp = event["competitions"][0]
            if event["season"]["type"] != 2 or comp.get("neutralSite") is not False:
                continue
            state = comp.get("status", event["status"])["type"]
            if completed is not None and bool(state["completed"]) != completed:
                continue
            sides = {t["homeAway"]: t for t in comp["competitors"]}
            h, a = sides["home"], sides["away"]
            if int(h["team"]["id"]) not in ALIASES or int(a["team"]["id"]) not in ALIASES:
                continue
            g = dict(
                id=str(event["id"]),
                at=timestamp(comp["date"]).isoformat(),
                home=str(h["team"]["id"]),
                away=str(a["team"]["id"]),
                home_name=h["team"]["displayName"],
                away_name=a["team"]["displayName"],
                home_outcome=h["team"]["name"],
                away_outcome=a["team"]["name"],
                state=state["state"],
            )
            if g["home"] == g["away"]:
                continue
            if state["completed"]:
                hs, aws = int(h["score"]), int(a["score"])
                if hs <= 0 or aws <= 0 or hs == aws:
                    continue
                g.update(target=int(hs > aws), home_score=hs, away_score=aws)
            result.append(g)
        except (KeyError, TypeError, ValueError, IndexError):
            continue
    return sorted(result, key=lambda g: (g["at"], g["id"]))


def event_slug(game):
    day = timestamp(game["at"]).astimezone(ZoneInfo("America/New_York")).date()
    return f"nba-{ALIASES[int(game['away'])]}-{ALIASES[int(game['home'])]}-{day}"


def match_market(game, event):
    slug = event_slug(game)
    if event.get("slug") != slug or event.get("sport", {}).get("sport") != "nba":
        raise ValueError("NBA event identity mismatch")
    if abs((timestamp(event["startTime"]) - timestamp(game["at"])).total_seconds()) > 60:
        raise ValueError("NBA event tipoff mismatch")
    teams = {t.get("ordering"): t for t in event.get("teams", [])}
    for side in ["home", "away"]:
        if teams.get(side, {}).get("abbreviation", "").lower() != ALIASES[int(game[side])]:
            raise ValueError("NBA team/order mismatch")
    matches = [
        m
        for m in event.get("markets", [])
        if m.get("slug") == slug and m.get("sportsMarketType") == "moneyline"
    ]
    if len(matches) != 1:
        raise ValueError("Canonical NBA moneyline unavailable")
    m = matches[0]
    outcomes = json.loads(m["outcomes"]) if isinstance(m["outcomes"], str) else m["outcomes"]
    tokens = (
        json.loads(m["clobTokenIds"]) if isinstance(m["clobTokenIds"], str) else m["clobTokenIds"]
    )
    if (
        len(outcomes) != 2
        or len(set(tokens)) != 2
        or set(outcomes) != {game["home_outcome"], game["away_outcome"]}
    ):
        raise ValueError("NBA moneyline outcomes/tokens mismatch")
    if not m.get("active") or m.get("closed") or not m.get("description"):
        raise ValueError("NBA moneyline inactive or missing rules")
    if abs((timestamp(m["gameStartTime"]) - timestamp(game["at"])).total_seconds()) > 60:
        raise ValueError("Moneyline start mismatch")
    return dict(
        condition=m["conditionId"],
        outcomes=outcomes,
        tokens=tokens,
        url="https://polymarket.com/event/" + slug,
        rules=m["description"],
        rules_sha256=digest(m["description"]),
        raw=m,
    )


def availability(game, injuries, receipt, summary, summary_receipt, official=None):
    teams = {str(t["id"]): t for t in injuries.get("injuries", [])}
    context = []
    for side in ["away", "home"]:
        team = teams.get(game[side])
        players = []
        if team:
            for injury in team.get("injuries", []):
                players.append(
                    dict(
                        name=injury.get("athlete", {}).get("displayName"),
                        status=injury.get("status"),
                        reported_at=injury.get("date"),
                        detail=injury.get("shortComment"),
                        fantasy_status=injury.get("details", {})
                        .get("fantasyStatus", {})
                        .get("description"),
                    )
                )
        starters = []
        for t in summary.get("boxscore", {}).get("players", []):
            if str(t.get("team", {}).get("id")) == game[side]:
                for group in t.get("statistics", []):
                    starters.extend(
                        p.get("athlete", {}).get("displayName")
                        for p in group.get("athletes", [])
                        if p.get("starter") is True
                    )
        day = timestamp(game["at"]).astimezone(ZoneInfo("America/New_York")).date()
        matchup = f"{ALIASES[int(game['away'])]}@{ALIASES[int(game['home'])]}".upper()
        official_team = (official or {}).get("teams", {}).get(f"{day}:{matchup}:{game[side]}")
        context.append(
            dict(
                team=game[side + "_name"],
                injuries=players,
                injury_status="SOURCE LIST" if team else "UNKNOWN",
                lineup_status="UNVERIFIED" if starters else "UNAVAILABLE",
                starters=sorted(set(x for x in starters if x)),
                official=official_team,
            )
        )
    return dict(
        teams=context,
        injury_source=receipt,
        lineup_source=summary_receipt,
        official_source={k: v for k, v in (official or {}).items() if k != "teams"},
        notes=[
            "ESPN status fields and commentary may conflict. "
            "Official report takes precedence when fresh.",
            "No supported pregame lineup confirmation is available; starter flags are not proof.",
            "Availability is context only; this model has no learned player-impact adjustment.",
        ],
    )
