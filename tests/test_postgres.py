"""Optional real PostgreSQL concurrency test; CI supplies an isolated service."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.copying.risk import CopyPolicy
from app.copying.service import detect, execute_signal
from app.copying.simulator import FeeSchedule
from app.db.base import Base
from app.db.evidence import Follower
from app.db.models import Market


@pytest.mark.asyncio
async def test_postgres_concurrent_copy_and_foreign_keys(monkeypatch):
    url = os.environ.get("POLYFLOW_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("isolated PostgreSQL service not configured")
    engine = create_async_engine(url)
    schema = "test_" + uuid4().hex
    async with engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        conn = await conn.execution_options(schema_translate_map={None: schema})
        await conn.run_sync(Base.metadata.create_all)
    mapped = engine.execution_options(schema_translate_map={None: schema})
    sessions = async_sessionmaker(mapped, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(settings, "copy_enabled", True)
    now = datetime.now(UTC)
    wallet = "0x" + "b" * 40
    policy = CopyPolicy(
        leaders=[wallet],
        paused=False,
        min_skill=0,
        min_copyability=0,
        require_positive_edge=False,
        processing_delay_seconds=0,
        slippage_buffer_bps=0,
    )
    try:
        async with sessions() as session:
            follower = Follower(
                id=uuid4().hex,
                initial_cash=1000,
                cash=1000,
                policy=policy.model_dump(),
                created_at=now - timedelta(hours=1),
            )
            session.add(follower)
            session.add(
                Market(condition_id="market", question="test only", active=True, closed=False)
            )
            await session.commit()
            key = await detect(
                session,
                follower,
                dict(
                    wallet=wallet,
                    asset="asset",
                    condition_id="market",
                    tx_hash="tx",
                    timestamp=now - timedelta(seconds=2),
                    side="BUY",
                    price=0.5,
                    size=50,
                ),
            )
            await session.commit()
        quote = {
            "asset_id": "asset",
            "market": "market",
            "timestamp": str(int(datetime.now(UTC).timestamp() * 1000)),
            "bids": [{"price": ".49", "size": "1000"}],
            "asks": [{"price": ".5", "size": "1000"}],
            "min_order_size": "1",
        }

        async def execute():
            async with sessions() as session:
                return await execute_signal(session, key, book=quote, fee=FeeSchedule(0))

        results = await asyncio.gather(execute(), execute())
        assert sum(r.get("duplicate", False) for r in results) == 1
        assert all(r["state"] == "FILLED" for r in results)
    finally:
        async with engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await engine.dispose()
