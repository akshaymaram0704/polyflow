"""Replay captured real observations through ingestion, ranking and FastAPI.

Uses an isolated database. No fixture generation, network orders or production
ranker writes. A forced history failure must leave the previous score usable.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import os
from collections import defaultdict
from pathlib import Path


async def check(capture, out):
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import func, select

    from app.clients.polymarket import data_api_aliases, normalize_trade
    from app.db.evidence import RealizedObservation, SkillSnapshot
    from app.db.models import Market, Trade, Trader
    from app.db.session import SessionLocal, init_db
    from app.ingestion import history, trades
    from app.main import app

    manifest = json.loads((capture / "capture-manifest.json").read_text())
    closed = defaultdict(list)
    tape = []
    for request in manifest["requests"]:
        if not request.get("sha256"):
            continue
        raw = json.loads(
            gzip.decompress((capture / "raw" / f"{request['sha256']}.json.gz").read_bytes())
        )
        if request["url"].endswith("/trades"):
            tape.extend(normalize_trade(r) for r in raw["data"])
        elif request["params"].get("status") == "CLOSED":
            closed[request["params"]["user"]].extend(data_api_aliases(r) for r in raw["data"])
    if not tape or not closed:
        raise ValueError("Real-data replay requires trades and closed observations")

    class RecordedClient:
        fail = False

        async def get_trades(self, condition_id=None, limit=100):
            return [r for r in tape if r["condition_id"] == condition_id][:limit]

        async def get_closed_positions(self, user):
            if self.fail:
                raise RuntimeError("Intentional retrain failure regression probe")
            return closed[user]

    client = RecordedClient()
    old_history, old_trades = history.get_client, trades.get_client
    history.get_client = trades.get_client = lambda: client
    await init_db()
    try:
        async with SessionLocal() as session:
            by_market = {r["condition_id"]: r for r in tape}
            for cid, r in by_market.items():
                session.add(
                    Market(condition_id=cid, question=r["title"], active=True, closed=False)
                )
            for wallet in closed:
                session.add(Trader(proxy_wallet=wallet))
            await session.commit()
            trade_first = await trades.sync_trades(
                session, markets_limit=len(by_market), per_market=1000
            )
            obs_first = await history.sync_history(session, list(closed))
            trade_repeat = await trades.sync_trades(
                session, markets_limit=len(by_market), per_market=1000
            )
            obs_repeat = await history.sync_history(session, list(closed))
            assert trade_first > 0 and obs_first > 0
            assert trade_repeat == obs_repeat == 0, "Repeat ingestion duplicated data"
            score_count = await session.scalar(select(func.count()).select_from(SkillSnapshot))
            client.fail = True
            await history.sync_history(session, [next(iter(closed))])
            assert (
                await session.scalar(select(func.count()).select_from(SkillSnapshot)) == score_count
            ), "Failed history refresh replaced prior scores"
            counts = {
                "trades": await session.scalar(select(func.count()).select_from(Trade)),
                "observations": await session.scalar(
                    select(func.count()).select_from(RealizedObservation)
                ),
                "scores": score_count,
            }
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            for path in (
                "/health",
                "/traders/leaderboard",
                "/product/discover",
                "/dashboard",
                "/product/status",
            ):
                response = await http.get(path)
                assert response.status_code == 200, (path, response.text[:200])
            discovery = (await http.get("/product/discover")).json()
            assert discovery["items"] and discovery["ranking_method"].startswith("realized-nig")
            assert discovery["source"] == "POLYMARKET OBSERVATIONS"
            status = (await http.get("/product/status")).json()
            assert status["live_operational"] is False
        out.write_text(
            json.dumps(
                {
                    "status": "PASSED",
                    "data": "captured real Polymarket v2 replay",
                    "counts": counts,
                    "duplicate_trade_inserts": trade_repeat,
                    "duplicate_observation_inserts": obs_repeat,
                    "failed_retrain_preserved_scores": True,
                    "discover_rows": len(discovery["items"]),
                    "ranker": discovery["ranking_method"],
                },
                indent=2,
            )
        )
    finally:
        history.get_client, trades.get_client = old_history, old_trades


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    db = a.out.with_suffix(".db").resolve()
    if db.exists():
        raise ValueError("Smoke database already exists; choose a fresh output path")
    os.environ.update(
        POLYFLOW_USE_FIXTURES="false",
        POLYFLOW_RUN_WORKER_IN_API="false",
        POLYFLOW_COPY_ENABLED="false",
        POLYFLOW_TRADING_ENABLED="false",
        POLYFLOW_ALPHA_ENABLED="false",
        POLYFLOW_DATABASE_URL=f"sqlite+aiosqlite:///{db}",
        POLYFLOW_REDIS_URL="redis://127.0.0.1:1/0",
    )
    asyncio.run(check(a.capture, a.out))


if __name__ == "__main__":
    main()
