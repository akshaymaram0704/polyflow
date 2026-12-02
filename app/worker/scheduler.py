"""APScheduler wiring for the ingestion + scoring pipeline."""

from __future__ import annotations

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import settings
from app.logging import get_logger
from app.worker import pipeline

log = get_logger(__name__)


def build_scheduler() -> AsyncIOScheduler:
    """Create the scheduler with all pipeline jobs registered (not yet started)."""
    scheduler = AsyncIOScheduler(timezone="UTC")

    scheduler.add_job(
        pipeline.job_sync_markets,
        "interval",
        minutes=settings.sync_markets_minutes,
        id="sync_markets",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        pipeline.job_sync_trades,
        "interval",
        minutes=settings.sync_trades_minutes,
        id="sync_trades",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        pipeline.job_sync_traders,
        "interval",
        minutes=settings.sync_traders_minutes,
        id="sync_traders",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        pipeline.job_scoring,
        "interval",
        minutes=settings.scoring_minutes,
        id="run_scoring",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        pipeline.job_history, "interval", seconds=60, id="history", max_instances=1, coalesce=True
    )
    from app.copying.worker import mark_portfolios, poll_copy_signals, shadow_observations

    scheduler.add_job(
        poll_copy_signals,
        "interval",
        seconds=settings.copy_poll_seconds,
        id="copy_poll",
        max_instances=1,
        coalesce=True,
    )
    from app.copying.reconcile import reconcile_paper

    scheduler.add_job(
        reconcile_paper, "interval", minutes=5, id="paper_reconcile", max_instances=1, coalesce=True
    )
    scheduler.add_job(
        mark_portfolios,
        "interval",
        seconds=settings.mark_refresh_seconds,
        id="portfolio_marks",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        shadow_observations,
        "interval",
        seconds=2,
        id="shadow_observations",
        max_instances=1,
        coalesce=True,
    )
    from app.alpha.jobs import alpha_cycle, alpha_definitions, alpha_labels, alpha_specializations
    from app.alpha.rest import verify_books

    for job, seconds, name in (
        (verify_books, 5, "alpha_rest"),
        (alpha_cycle, settings.alpha_decision_seconds, "alpha_router"),
        (alpha_definitions, 120, "alpha_definitions"),
        (alpha_labels, 5, "alpha_labels"),
        (alpha_specializations, 300, "alpha_specializations"),
    ):
        scheduler.add_job(job, "interval", seconds=seconds, id=name, max_instances=1, coalesce=True)
    if settings.nba_enabled:
        from app.db.base import utcnow
        from app.nba.official import refresh as refresh_official
        from app.nba.roles import refresh as refresh_roles
        from app.nba.service import reconcile, refresh

        scheduler.add_job(
            reconcile,
            "interval",
            minutes=2,
            id="nba_settlements",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=120,
            next_run_time=utcnow(),
        )

        scheduler.add_job(
            refresh_official,
            "interval",
            minutes=5,
            id="nba_official_report",
            misfire_grace_time=300,
            max_instances=1,
            coalesce=True,
            next_run_time=utcnow(),
        )

        scheduler.add_job(
            refresh_roles,
            "interval",
            hours=6,
            id="nba_player_roles",
            max_instances=1,
            coalesce=True,
            next_run_time=utcnow(),
        )

        scheduler.add_job(
            refresh,
            "interval",
            seconds=30,
            id="nba_research",
            misfire_grace_time=30,
            max_instances=1,
            coalesce=True,
            next_run_time=utcnow(),
        )
    return scheduler
