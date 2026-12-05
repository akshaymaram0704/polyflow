"""Refresh prior-player facts from the public NBA archive. No model refitting in the worker."""

import asyncio
import hashlib
import json
import shutil
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from app.config import settings
from app.logging import get_logger
from app.nba.model import timestamp
from app.nba.sources import ALIASES

BASE = "https://basketball-data.billmill.org/nba"
log = get_logger(__name__)


def refresh_files(root):
    import duckdb  # Optional NBA extra; portable model inference itself does not require it.

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    if shutil.disk_usage(root).free < 1024**3:
        raise ValueError("NBA archive disk space below 1 GiB")
    season = now.year + (now.month >= 10)
    records, receipts = defaultdict(list), []
    conn = duckdb.connect()
    conn.execute("SET TimeZone='UTC'")
    try:
        with httpx.Client(timeout=30) as client:
            meta = client.get(BASE + "/metadata.json")
            meta.raise_for_status()
            meta_hash = hashlib.sha256(meta.content).hexdigest()
            (root / (meta_hash + ".json")).write_bytes(meta.content)
            receipts.append(dict(url=str(meta.url), received_at=now.isoformat(), sha256=meta_hash))
            metadata = meta.json()["datasets"]
            for dataset in ["team_seasons", "player_seasons", "schedule", "player_game_logs"]:
                updated = metadata[dataset]["updated"]
                if not 0 <= (now - timestamp(updated)).total_seconds() <= 36 * 3600:
                    raise ValueError("Upstream NBA dataset is stale: " + dataset)
                for year in [season - 1, season]:
                    url = f"{BASE}/stats/{dataset}/season={year}/data.parquet"
                    response = client.get(url)
                    response.raise_for_status()
                    fingerprint = hashlib.sha256(response.content).hexdigest()
                    path = root / (fingerprint + ".parquet")
                    if not path.exists():
                        path.write_bytes(response.content)
                    receipt = dict(
                        url=url,
                        received_at=datetime.now(UTC).isoformat(),
                        sha256=fingerprint,
                        upstream_updated_at=updated,
                    )
                    receipts.append(receipt)
                    with (root / "receipts.jsonl").open("a") as stream:
                        stream.write(json.dumps(receipt) + "\n")
                    result = conn.execute("select * from read_parquet(?)", [str(path)])
                    columns = [c[0] for c in result.description]
                    records[dataset].extend(
                        dict(zip(columns, r, strict=True)) for r in result.fetchall()
                    )
    finally:
        conn.close()
    inverse = {v.upper(): str(k) for k, v in ALIASES.items()}
    crosswalk = {
        t["team_id"]: inverse[t["nba_abbrev"]] for t in records["team_seasons"] if t["is_nba"]
    }
    schedule = {
        g["game_id"]: g
        for g in records["schedule"]
        if g["game_type"] == "regular_season"
        and g["neutral_site"] is False
        and g["start_time"] is not None
    }
    histories = defaultdict(list)
    for p in records["player_game_logs"]:
        g = schedule.get(p["game_id"])
        if (
            g
            and p["min"] is not None
            and p["min"] > 0
            and p["team_id"] in crosswalk
            and now - timedelta(days=365) <= g["start_time"] < now
        ):
            histories[p["player_id"]].append(
                dict(
                    at=g["start_time"].isoformat(),
                    team=crosswalk[p["team_id"]],
                    minutes=float(p["min"]),
                    points=float(p["pts"]),
                )
            )
    if not histories:
        raise ValueError("No current player-role history")
    roles = dict(
        generated_at=now.isoformat(),
        sources=receipts,
        names={p["player_id"]: p["name"] for p in records["player_seasons"] if p["name"]},
        histories={k: sorted(v, key=lambda r: r["at"])[-30:] for k, v in histories.items()},
        source_latest_game=max(r["at"] for rs in histories.values() for r in rs),
    )
    path = root / "player-roles.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(roles, separators=(",", ":")))
    temporary.replace(path)
    return roles


async def refresh():
    if not settings.nba_enabled or settings.use_fixtures:
        return
    try:
        roles = await asyncio.to_thread(refresh_files, settings.nba_archive_dir)
        log.info("NBA player roles refreshed: %s players", len(roles["histories"]))
    except Exception as exc:
        log.warning("NBA player roles unavailable: %s", str(exc)[:250])
