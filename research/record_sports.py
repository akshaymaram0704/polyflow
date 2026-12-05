"""Bounded public sports tape collection in an isolated research database."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path


def select_markets(rows, count, now):
    eligible = [
        r
        for r in rows
        if r.get("category", "").lower() == "sports"
        and r.get("active")
        and not r.get("closed")
        and len(r.get("clob_token_ids", [])) == len(r.get("outcomes", [])) >= 2
    ]

    def order(r):
        end = r.get("end_date")
        near = end is not None and now - timedelta(hours=12) <= end <= now + timedelta(days=2)
        return (not near, -r.get("liquidity", 0), r["condition_id"])

    return sorted(eligible, key=order)[:count]


def remaining_seconds(start, started_at, minutes):
    """Respect both elapsed and wall deadlines, including laptop suspend/resume."""
    return max(
        0,
        min(
            minutes * 60 - (time.monotonic() - start),
            (started_at + timedelta(minutes=minutes) - datetime.now(UTC)).total_seconds(),
        ),
    )


async def record(root, minutes, markets):
    from app.cache.redis import close_cache
    from app.clients.polymarket import close_client
    from app.db.session import engine
    from research.overnight import atomic, now

    try:
        await capture(root, minutes, markets)
    except Exception as exc:
        path = root / "recording-status.json"
        previous = json.loads(path.read_text()) if path.exists() else {}
        atomic(
            path,
            {
                **previous,
                "stage": "failed",
                "failed_at": now(),
                "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                "orders_enabled": False,
            },
        )
        raise
    finally:
        await close_client()
        await close_cache()
        await engine.dispose()


async def capture(root, minutes, markets):
    from sqlalchemy import func, select

    from app.alpha.feed import run_recorder
    from app.clients.polymarket import get_client
    from app.db.alpha import MarketSample, TapeEvent
    from app.db.evidence import DataState
    from app.db.models import Market
    from app.db.session import SessionLocal, init_db
    from research.overnight import atomic, digest, now

    await init_db()
    selected = select_markets(
        await asyncio.wait_for(get_client().get_sports_markets(300), 120),
        markets,
        datetime.now(UTC),
    )
    if len(selected) < 3:
        raise ValueError("Fewer than three official sports markets available")
    async with SessionLocal() as session:
        for row in selected:
            session.add(
                Market(**{k: v for k, v in row.items() if k in Market.__table__.columns.keys()})
            )
        await session.commit()
    atomic(
        root / "universe.json",
        {
            "selected_at": now(),
            "selection": "official sports tag; near-term markets then liquidity",
            "source_commit": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], text=True
            ).strip(),
            "source_dirty": bool(
                subprocess.check_output(["git", "status", "--porcelain"], text=True).strip()
            ),
            "recorder_sha256": {
                path: digest(Path(__file__).resolve().parents[1] / path)
                for path in (
                    "research/record_sports.py",
                    "app/alpha/feed.py",
                    "app/alpha/continuity.py",
                )
            },
            "markets": json.loads(json.dumps(selected, default=str)),
        },
    )
    stop = asyncio.Event()
    task = asyncio.create_task(run_recorder(stop))
    start = time.monotonic()
    started_at = datetime.now(UTC)
    status = {}
    try:
        while remaining_seconds(start, started_at, minutes) > 0:
            if task.done():
                task.result()
                raise RuntimeError("Recorder stopped before deadline")
            async with SessionLocal() as session:
                events = await session.scalar(select(func.count()).select_from(TapeEvent))
                samples = await session.scalar(select(func.count()).select_from(MarketSample))
                covered = await session.scalar(
                    select(func.count(func.distinct(MarketSample.market)))
                )
                feed = await session.get(DataState, "feed:alpha_market")
            status = {
                "at": now(),
                "stage": "recording",
                "events": events,
                "samples": samples,
                "markets": covered,
                "elapsed_seconds": time.monotonic() - start,
                "maximum_minutes": minutes,
                "orders_enabled": False,
                "started_at": started_at.isoformat(),
                "deadline_at": (started_at + timedelta(minutes=minutes)).isoformat(),
                "continuity": feed.value.get("continuity", {}) if feed else {},
            }
            atomic(root / "recording-status.json", status)
            print(json.dumps(status), flush=True)
            if sum(p.stat().st_size for p in root.glob("*.db*")) >= 512 * 1024 * 1024:
                status["early_stop"] = "512 MiB database guard"
                break
            await asyncio.sleep(min(30, remaining_seconds(start, started_at, minutes)))
    finally:
        stop.set()
        await asyncio.wait_for(task, 20)
        async with SessionLocal() as session:
            feed = await session.get(DataState, "feed:alpha_market")
            status.update(
                events=await session.scalar(select(func.count()).select_from(TapeEvent)),
                samples=await session.scalar(select(func.count()).select_from(MarketSample)),
                markets=await session.scalar(
                    select(func.count(func.distinct(MarketSample.market)))
                ),
                elapsed_seconds=time.monotonic() - start,
                wall_elapsed_seconds=(datetime.now(UTC) - started_at).total_seconds(),
                continuity=feed.value.get("continuity", {}) if feed else {},
            )
    atomic(
        root / "recording-status.json",
        {
            **status,
            "stage": "completed",
            "finished_at": now(),
            "database_sha256": digest(root / "tape.db"),
        },
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--minutes", type=int, default=20, choices=range(1, 121))
    p.add_argument("--markets", type=int, default=20, choices=range(3, 101))
    a = p.parse_args()
    a.state.mkdir(parents=True, exist_ok=False)
    os.environ.update(
        POLYFLOW_DATABASE_URL="sqlite+aiosqlite:///" + str((a.state / "tape.db").resolve()),
        POLYFLOW_USE_FIXTURES="false",
        POLYFLOW_RUN_WORKER_IN_API="false",
        POLYFLOW_TRADING_ENABLED="false",
        POLYFLOW_COPY_ENABLED="false",
        POLYFLOW_ALPHA_ENABLED="true",
        POLYFLOW_ALPHA_PAPER_EXECUTE="false",
        POLYFLOW_ALPHA_CATEGORIES="Sports",
        POLYFLOW_ALPHA_MARKET_LIMIT=str(a.markets),
        POLYFLOW_ALPHA_SAMPLE_SECONDS="1",
        POLYFLOW_REDIS_URL="redis://127.0.0.1:1/0",
    )
    asyncio.run(record(a.state, a.minutes, a.markets))


if __name__ == "__main__":
    main()
