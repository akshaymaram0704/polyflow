"""Public provider lineup evidence; projections and boxscore flags are never confirmation."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from app.nba.availability_model import name_key
from app.nba.model import timestamp
from app.nba.sources import ALIASES, digest, event_slug

URL = "https://www.rotowire.com/basketball/nba-lineups.php"


def parse(html, receipt, previous=None):
    soup = BeautifulSoup(html, "html.parser")
    main = soup.select_one('main[data-sportfull="basketball"][data-gamedate]')
    if main is None:
        raise ValueError("Lineup page date/sport missing")
    day = datetime.strptime(main["data-gamedate"], "%Y-%m-%d").date()
    inverse = {v.upper(): str(k) for k, v in ALIASES.items()}
    result = {}
    for card in main.select(".lineup.is-nba"):
        try:
            away = inverse[card.select_one(".lineup__team.is-visit .lineup__abbr").text.strip()]
            home = inverse[card.select_one(".lineup__team.is-home .lineup__abbr").text.strip()]
            time = card.select_one(".lineup__time").text.strip()
            at = (
                datetime.strptime(f"{day} {time}", "%Y-%m-%d %I:%M %p ET")
                .replace(tzinfo=ZoneInfo("America/New_York"))
                .astimezone(UTC)
            )
        except (AttributeError, KeyError, ValueError):
            continue  # Unknown identity/time cannot be used, including postponed games.
        slug = event_slug(dict(at=at.isoformat(), home=home, away=away))
        if slug in result:
            raise ValueError("Duplicate lineup matchup")
        teams = {}
        for side, cls in [("home", "is-home"), ("away", "is-visit")]:
            listing = card.select_one(".lineup__list." + cls)
            if listing is None:
                continue
            status_node = listing.select_one(".lineup__status")
            status = "UNKNOWN"
            if status_node:
                text = status_node.get_text(" ", strip=True)
                classes = status_node.get("class", [])
                if (
                    text == "Confirmed Lineup"
                    and "is-confirmed" in classes
                    and "is-expected" not in classes
                ):
                    status = "PROVIDER CONFIRMED"
                elif text == "Expected Lineup" and "is-expected" in classes:
                    status = "EXPECTED"
            starters = []
            for li in listing.find_all("li", recursive=False):
                if "lineup__title" in li.get("class", []):
                    break  # Remaining players are the availability list, not starters.
                if "lineup__player" in li.get("class", []):
                    link = li.select_one("a[title]")
                    if link:
                        starters.append(link["title"].strip())
            if len(starters) != 5 or len({name_key(n) for n in starters}) != 5:
                status = "INVALID"
            observed = timestamp(receipt["received_at"])
            if observed >= at and status == "PROVIDER CONFIRMED":
                status = "OBSERVED AFTER TIPOFF"
            fingerprint = digest(sorted(name_key(n) for n in starters))
            prior = (previous or {}).get("games", {}).get(slug, {}).get("teams", {}).get(side, {})
            first = None
            if status == "PROVIDER CONFIRMED":
                first = (
                    prior.get("first_confirmed_at") or receipt["received_at"]
                    if prior.get("status") == status and prior.get("fingerprint") == fingerprint
                    else receipt["received_at"]
                )
            teams[side] = dict(
                status=status, starters=starters, fingerprint=fingerprint, first_confirmed_at=first
            )
        result[slug] = dict(at=at.isoformat(), home=home, away=away, teams=teams)
    if not result:
        raise ValueError("No identifiable NBA lineup cards")
    return dict(games=result, source=receipt, provider="RotoWire")


def attach(context, game, snapshot, now):
    source = (snapshot or {}).get("source", {})
    found = (snapshot or {}).get("games", {}).get(event_slug(game))
    valid = (
        found is not None
        and source.get("received_at")
        and 0 <= (now - timestamp(source["received_at"])).total_seconds() <= 300
        and abs((timestamp(found["at"]) - timestamp(game["at"])).total_seconds()) <= 60
        and now < timestamp(game["at"])
    )
    official = context.get("official_source", {})
    fresh_official = (
        official.get("published_at")
        and 0 <= (now - timestamp(official["published_at"])).total_seconds() <= 3600
    )
    for team, side in zip(context["teams"], ["away", "home"], strict=True):
        lineup = found["teams"].get(side, {}) if valid else {}
        team["lineup_status"] = lineup.get("status", "UNAVAILABLE")
        team["starters"] = lineup.get("starters", [])
        team["first_confirmed_at"] = lineup.get("first_confirmed_at")
        team["lineup_conflicts"] = []
        if fresh_official and team.get("official"):
            out = {name_key(p["name"]) for p in team["official"]["players"] if p["status"] == "Out"}
            team["lineup_conflicts"] = [n for n in team["starters"] if name_key(n) in out]
            if team["lineup_conflicts"]:
                team["lineup_status"] = "CONFLICT WITH OFFICIAL REPORT"
        if not valid:
            team["first_confirmed_at"] = None
    context["lineup_source"] = source
    context["lineups_confirmed"] = all(
        t["lineup_status"] == "PROVIDER CONFIRMED" for t in context["teams"]
    )
    context["notes"] = [
        "Expected starters are projections. Confirmation requires an explicit RotoWire "
        "confirmation before tipoff.",
        "Late scratches remain possible. Fresh official Out conflicts block confirmation.",
        "Availability challenger is experimental and did not improve the paired test.",
    ]
    return context
