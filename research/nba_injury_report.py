"""Import a discovered official NBA PDF; never guess unlisted report URLs."""

import argparse
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pymupdf

from research.overnight import atomic

NAMES = [
    "Atlanta Hawks",
    "Boston Celtics",
    "New Orleans Pelicans",
    "Chicago Bulls",
    "Cleveland Cavaliers",
    "Dallas Mavericks",
    "Denver Nuggets",
    "Detroit Pistons",
    "Golden State Warriors",
    "Houston Rockets",
    "Indiana Pacers",
    "LA Clippers",
    "Los Angeles Lakers",
    "Miami Heat",
    "Milwaukee Bucks",
    "Minnesota Timberwolves",
    "Brooklyn Nets",
    "New York Knicks",
    "Orlando Magic",
    "Philadelphia 76ers",
    "Phoenix Suns",
    "Portland Trail Blazers",
    "Sacramento Kings",
    "San Antonio Spurs",
    "Oklahoma City Thunder",
    "Utah Jazz",
    "Washington Wizards",
    "Toronto Raptors",
    "Memphis Grizzlies",
    "Charlotte Hornets",
]


def parse(raw):
    doc = pymupdf.open(stream=raw, filetype="pdf")
    teams = {}
    team = None
    matchup = None
    game_date = None
    header = re.search(
        r"Injury Report:\s*(\d\d/\d\d/\d\d\s+\d\d:\d\d\s+[AP]M)", doc[0].get_text(sort=True)
    )
    if not header:
        raise ValueError("Official report timestamp missing")
    at = (
        datetime.strptime(header[1], "%m/%d/%y %I:%M %p")
        .replace(tzinfo=ZoneInfo("America/New_York"))
        .astimezone(UTC)
    )
    for page in doc:
        # Columns from the official landscape report. Unexpected geometry fails closed.
        if not 840 < page.rect.width < 843:
            raise ValueError("Unexpected report layout")
        words = page.get_text("words", sort=True)
        rows = {}
        for x0, y0, _x1, _y1, word, *_ in words:
            if y0 < 78 or y0 > 525:
                continue
            rows.setdefault(round(y0 / 2) * 2, []).append((x0, word))
        for _, row in sorted(rows.items()):

            def col(low, high, row=row):
                return " ".join(w for x, w in sorted(row) if low <= x < high)

            date_text = col(0, 110)
            if re.fullmatch(r"\d{2}/\d{2}/\d{4}", date_text):
                game_date = datetime.strptime(date_text, "%m/%d/%Y").date().isoformat()
            found = col(195, 260)
            if re.fullmatch("[A-Z]{2,3}@[A-Z]{2,3}", found):
                matchup = found
            name = col(260, 420)
            if name in NAMES:
                if not game_date or not matchup:
                    raise ValueError("Injury report game identity is missing")
                team_id = str(NAMES.index(name) + 1)
                team = f"{game_date}:{matchup}:{team_id}"
                if team in teams:
                    raise ValueError("Duplicate injury report game/team section")
                teams[team] = dict(
                    team=name,
                    team_id=team_id,
                    game_date=game_date,
                    matchup=matchup,
                    status="SUBMITTED",
                    players=[],
                )
            player, status = col(420, 580), col(580, 665)
            if team and "NOT YET SUBMITTED" in col(580, 825):
                teams[team]["status"] = "NOT SUBMITTED"
            if (
                player
                and status in ["Out", "Doubtful", "Questionable", "Probable", "Available"]
                and team
            ):
                teams[team]["players"].append(dict(name=player, status=status))
    if len(teams) < 2:
        raise ValueError("No valid report teams")
    return dict(published_at=at.isoformat(), teams=teams)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    if not re.fullmatch(
        r"https://ak-static.cms.nba.com/referee/injury/Injury-Report_[0-9_-]+[AP]M\.pdf", a.url
    ):
        raise ValueError("Use an official discovered NBA report URL")
    r = httpx.get(a.url, timeout=20)
    r.raise_for_status()
    data = parse(r.content)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fingerprint = hashlib.sha256(r.content).hexdigest()
    (a.out.parent / (fingerprint + ".pdf")).write_bytes(r.content)
    data.update(
        url=a.url,
        sha256=fingerprint,
        received_at=datetime.now(UTC).isoformat(),
        refresh_status="MANUAL SNAPSHOT; automatic NBA website access returned HTTP 403",
    )
    atomic(a.out, data)
    print(
        json.dumps(
            dict(
                teams=len(data["teams"]),
                players=sum(len(t["players"]) for t in data["teams"].values()),
                published_at=data["published_at"],
            )
        )
    )


if __name__ == "__main__":
    main()
