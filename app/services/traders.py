"""Read services for traders, scores and the leaderboard."""

from __future__ import annotations

import json

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.copying.simulator import copyability
from app.db.base import utcnow
from app.db.evidence import CopySignal, DataState, SkillSnapshot
from app.db.models import Trader, TraderPosition, TraderScore
from app.scoring.skill import utc


async def leaderboard(
    session: AsyncSession,
    *,
    window: str = "all",
    limit: int = 50,
    offset: int = 0,
    sort: str = "skill",
) -> list[dict]:
    """Top traders by composite score, joined with their aggregate PnL."""
    source = await session.get(DataState, "source")
    latest = select(func.max(SkillSnapshot.as_of)).scalar_subquery()
    stmt = (
        select(TraderScore, Trader, SkillSnapshot)
        .join(Trader, Trader.proxy_wallet == TraderScore.proxy_wallet)
        .outerjoin(
            SkillSnapshot,
            (SkillSnapshot.wallet == Trader.proxy_wallet) & (SkillSnapshot.as_of == latest),
        )
        .where(TraderScore.window == window)
        .order_by(
            *(
                [SkillSnapshot.score.desc().nullslast()]
                if sort == "skill"
                else [Trader.total_pnl.desc()]
                if sort == "pnl"
                else [TraderScore.composite.desc()]
            ),
            Trader.proxy_wallet.asc(),
        )
        .limit(limit)
        .offset(offset)
    )
    rows = (await session.execute(stmt)).all()
    wallet_set = [trader.proxy_wallet for _, trader, _ in rows]
    attempts = (
        await session.execute(
            select(CopySignal).where(
                CopySignal.wallet.in_(wallet_set),
                CopySignal.side == "BUY",
                CopySignal.state.in_(("FILLED", "PARTIALLY_FILLED", "FAILED")),
            )
        )
    ).scalars()
    grouped = {}
    for signal in attempts:
        if "fill_fraction" not in signal.decision:
            continue
        identity = json.dumps(signal.decision.get("raw", {}), sort_keys=True)
        group = grouped.setdefault(signal.wallet, {})
        group[identity] = min(group.get(identity, 1.0), signal.decision["fill_fraction"])
    capture = {
        wallet: copyability([{"fill_fraction": v} for v in group.values()])
        for wallet, group in grouped.items()
    }
    return [
        {
            "rank": score.rank,
            "skill_score": skill.score
            if skill
            and (utcnow() - utc(skill.as_of)).total_seconds() <= settings.score_max_age_seconds
            else None,
            "skill_evidence": skill.evidence if skill else {},
            "copyability_score": capture.get(trader.proxy_wallet, {}).get("score"),
            "copyability_evidence": capture.get(trader.proxy_wallet, {}),
            "expected_copy_return": None,
            "model_version": skill.model_version if skill else None,
            "computed_at": utc(skill.as_of if skill else score.computed_at),
            "data_source": source.value.get("source", "unknown") if source else "unknown",
            "stale": (utcnow() - utc(skill.as_of if skill else score.computed_at)).total_seconds()
            > settings.score_max_age_seconds,
            "legacy_rank": score.rank,
            "proxy_wallet": score.proxy_wallet,
            "username": trader.username,
            "composite": score.composite,
            "profitability": score.profitability,
            "consistency": score.consistency,
            "sizing": score.sizing,
            "risk_adjusted": score.risk_adjusted,
            "total_pnl": trader.total_pnl,
        }
        for score, trader, skill in rows
    ]


async def get_trader(session: AsyncSession, wallet: str) -> Trader | None:
    stmt = (
        select(Trader)
        .where(Trader.proxy_wallet == wallet)
        .options(selectinload(Trader.positions), selectinload(Trader.scores))
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def top_positions(
    session: AsyncSession, wallet: str, limit: int = 50
) -> list[TraderPosition]:
    stmt = (
        select(TraderPosition)
        .where(TraderPosition.proxy_wallet == wallet)
        .order_by(TraderPosition.current_value.desc())
        .limit(limit)
    )
    return list((await session.execute(stmt)).scalars())


async def leaderboard_status(session) -> dict:
    state = await session.get(DataState, "source")
    run = await session.get(DataState, "skill_run")
    return {
        "data_source": state.value.get("source", "unknown") if state else "unknown",
        "configured_source": "synthetic" if settings.use_fixtures else "polymarket",
        "last_run": run.value if run else None,
        "model_status": "unvalidated",
        "live_execution_available": False,
        "refresh_seconds": 60,
        "supported_windows": ["all"],
    }
