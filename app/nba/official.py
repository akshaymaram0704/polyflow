"""Official NBA report parsing and public-link discovery; failures retain stale labels."""

import asyncio
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

from app.config import settings
from app.logging import get_logger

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
    import pymupdf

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


INDEX = "https://www.nba.com/players/injury-report"
PDF = re.compile(
    r"https://ak-static\.cms\.nba\.com/referee/injury/Injury-Report_[0-9_-]+[AP]M\.pdf"
)
log = get_logger(__name__)


def update(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=20, follow_redirects=True) as client:
        response = client.get(INDEX)
        response.raise_for_status()
        html = response.text
        index_hash = hashlib.sha256(response.content).hexdigest()
        (root / (index_hash + ".html")).write_bytes(response.content)
        urls = {
            a.get("href")
            for a in BeautifulSoup(html, "html.parser").select("a[href]")
            if PDF.fullmatch(a.get("href", ""))
        }
        if not urls:
            raise ValueError("Official index contains no supported report links")

        def published(url):
            match = re.search(r"Injury-Report_(\d{4}-\d{2}-\d{2})_(\d{2})_(\d{2})([AP]M)", url)
            if not match:
                return datetime.min.replace(tzinfo=UTC)
            return (
                datetime.strptime(" ".join(match.groups()), "%Y-%m-%d %I %M %p")
                .replace(tzinfo=ZoneInfo("America/New_York"))
                .astimezone(UTC)
            )

        now = datetime.now(UTC)
        eligible = [u for u in urls if 0 <= (now - published(u)).total_seconds() <= 3600]
        if not eligible:
            raise ValueError("Official index has no report published within the last hour")
        url = max(eligible, key=published)
        response = client.get(url)
        response.raise_for_status()
        result = parse(response.content)
        if datetime.fromisoformat(result["published_at"]) != published(url):
            raise ValueError("Official PDF header and linked timestamp disagree")
        fingerprint = hashlib.sha256(response.content).hexdigest()
        (root / (fingerprint + ".pdf")).write_bytes(response.content)
        result.update(
            url=url,
            sha256=fingerprint,
            received_at=datetime.now(UTC).isoformat(),
            index_sha256=index_hash,
            refresh_status="AUTOMATIC PUBLIC INDEX",
        )
        (root / ("official-" + fingerprint + ".json")).write_text(json.dumps(result))
        temporary = root / "official-injuries.tmp"
        temporary.write_text(json.dumps(result))
        temporary.replace(root / "official-injuries.json")
        return result


async def refresh():
    if not settings.nba_enabled or settings.use_fixtures:
        return
    try:
        result = await asyncio.to_thread(update, settings.nba_archive_dir)
        status = dict(status="CURRENT", published_at=result["published_at"])
    except Exception as exc:
        status = dict(status="UNAVAILABLE", error=str(exc)[:250])
        log.warning("NBA official report refresh unavailable: %s", status["error"])
    root = Path(settings.nba_archive_dir)
    root.mkdir(parents=True, exist_ok=True)
    temporary = root / "official-refresh.tmp"
    temporary.write_text(json.dumps(dict(**status, checked_at=datetime.now(UTC).isoformat())))
    temporary.replace(root / "official-refresh.json")
