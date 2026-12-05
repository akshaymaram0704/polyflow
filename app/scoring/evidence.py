"""Scheduled evidence snapshots; leaderboard reads never retrain a model."""

import asyncio

from sqlalchemy import select

from app.db.base import utcnow
from app.db.evidence import DataState, RealizedObservation, SkillSnapshot
from app.db.models import Trader
from app.scoring.skill import MODEL_VERSION, skill_score


async def run_skill_scoring(session) -> int:
    now = utcnow()
    wallets = (await session.execute(select(Trader.proxy_wallet))).scalars().all()
    count = 0
    for wallet in wallets:
        observations = (
            await session.execute(
                select(RealizedObservation).where(
                    RealizedObservation.wallet == wallet, RealizedObservation.known_at <= now
                )
            )
        ).scalars()
        inputs = [
            {
                k: getattr(row, k)
                for k in ("event_at", "known_at", "condition_id", "asset", "cost", "pnl")
            }
            for row in observations
        ]
        result = await asyncio.to_thread(skill_score, inputs, now)
        session.add(
            SkillSnapshot(
                wallet=wallet,
                as_of=now,
                model_version=MODEL_VERSION,
                score=result["score"],
                eligible=result["eligible"],
                evidence=result,
            )
        )
        count += int(result["eligible"])
        await session.commit()
    await session.merge(
        DataState(
            key="skill_run",
            value={
                "as_of": now.isoformat(),
                "model_version": MODEL_VERSION,
                "eligible": count,
                "wallets": len(wallets),
            },
            updated_at=now,
        )
    )
    await session.commit()
    return count
