"""Liveness / readiness endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache.redis import MemoryCache, get_cache
from app.config import settings
from app.db.session import get_session
from app.schemas.models import HealthOut

router = APIRouter(tags=["health"])


@router.get("/health/product")
async def product_readiness(session: AsyncSession = Depends(get_session)):
    from app.alpha.market_view import sports_quotes
    from app.api.routes.product import canonical
    from app.db.base import utcnow
    from app.db.evidence import DataState

    quotes = await sports_quotes(session, utcnow())
    fresh = sum(q["fresh"] for q in quotes)
    follower = await canonical(session)
    control = await session.get(DataState, "copy_control")
    paused = (
        not control
        or control.value.get("paused", True)
        or bool(follower and follower.policy.get("paused", True))
    )
    workflow = "WAITING"
    if fresh and settings.alpha_paper_execute and not settings.use_fixtures:
        workflow = "SETUP REQUIRED" if not follower else "PAUSED" if paused else "AVAILABLE"
    return {
        "paper_workflow": workflow,
        "fresh_sports_outcomes": fresh,
        "data_mode": "fixtures" if settings.use_fixtures else "public-market-data",
        "account_scope": "single operator",
        "wallet_execution": "NOT IMPLEMENTED",
        "validated_game_predictions": False,
        "public_multiuser_release_ready": False,
        "release_blockers": [
            "Per-user authentication and isolated portfolios are not implemented.",
            "Wallet signing, order reconciliation and unknown-order recovery are not implemented.",
            "The research price model has not established a predictive trading edge.",
        ],
    }


@router.get("/health", response_model=HealthOut)
async def health() -> HealthOut:
    """Cheap liveness check."""
    return HealthOut(status="ok", mode="fixtures" if settings.use_fixtures else "live")


@router.get("/health/ready", response_model=HealthOut)
async def ready(response: Response, session: AsyncSession = Depends(get_session)) -> HealthOut:
    """Readiness check: verifies DB and cache connectivity."""
    db_ok = True
    try:
        await session.execute(text("SELECT 1"))
    except Exception:
        db_ok = False

    cache = await get_cache()
    cache_ok = await cache.ping() and not (
        settings.env == "production" and isinstance(cache, MemoryCache)
    )
    status = "ok" if (db_ok and cache_ok) else "degraded"
    response.status_code = 200 if status == "ok" else 503
    return HealthOut(
        status=status,
        mode="fixtures" if settings.use_fixtures else "live",
        database=db_ok,
        cache=cache_ok,
    )
