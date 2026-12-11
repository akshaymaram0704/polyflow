"""FastAPI application factory + lifespan wiring."""

from __future__ import annotations

import asyncio
import contextlib
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import (
    alpha,
    backtest,
    copying,
    health,
    markets,
    product,
    recommendations,
    stream,
    traders,
    trading,
)
from app.cache.redis import close_cache, get_cache
from app.clients.polymarket import close_client
from app.config import settings
from app.db.session import init_db
from app.logging import configure_logging, get_logger

log = get_logger(__name__)

STATIC_DIR = Path(__file__).parent / "web" / "static"

DESCRIPTION = """
PolyFlow measures prediction-market opportunities and executes guarded paper strategies.
Market tape + smart-wallet evidence → alpha → net edge → shared risk → paper ledger.
Profitability is unvalidated. Live alpha execution is unavailable.
"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    log.info(
        "Starting PolyFlow API (mode=%s)",
        "fixtures" if settings.use_fixtures else "public-data-paper",
    )
    # On SQLite / offline runs, create tables directly. Postgres uses Alembic.
    if settings.is_sqlite:
        await init_db()
    await get_cache()  # warm the cache connection (or memory fallback)

    stop = asyncio.Event()
    bg_tasks: list[asyncio.Task] = []
    if settings.run_worker_in_api:
        bg_tasks = await _start_in_process_worker(stop, app)

    yield

    if getattr(app.state, "scheduler", None):
        app.state.scheduler.shutdown(wait=False)
    stop.set()
    for task in bg_tasks:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    await close_cache()
    await close_client()


async def _start_in_process_worker(stop: asyncio.Event, app: FastAPI) -> list[asyncio.Task]:
    """Start independent copy polling and immediate background historical ingestion."""
    from app.worker import pipeline
    from app.worker.scheduler import build_scheduler

    scheduler = build_scheduler()
    app.state.scheduler = scheduler
    scheduler.start()

    async def seed():
        # Existing histories begin immediately; empty installs discover candidates next.
        for step in (
            pipeline.job_history,
            pipeline.job_sync_markets,
            pipeline.job_sync_trades,
            pipeline.job_sync_traders,
            pipeline.job_history,
            pipeline.job_scoring,
        ):
            try:
                await step()
            except Exception as exc:
                log.error("initial %s failed: %s", step.__name__, exc)

    # No market/history network call delays HTTP readiness or the copy scheduler.
    seed_task = asyncio.create_task(seed(), name="startup-ingestion")
    from app.alpha.feed import run_recorder

    return [seed_task, asyncio.create_task(run_recorder(stop), name="market-recorder")]


def create_app() -> FastAPI:
    app = FastAPI(
        title="PolyFlow",
        version="0.1.0",
        description=DESCRIPTION,
        lifespan=lifespan,
    )
    app.include_router(health.router)
    app.include_router(markets.router)
    app.include_router(traders.router)
    app.include_router(product.router)
    app.include_router(alpha.router)
    # Compatibility endpoints exist only in explicitly synthetic test mode.
    # The normal product cannot reach legacy signals, synthetic backtests or old orders.
    if settings.use_fixtures:
        app.include_router(recommendations.router)
        app.include_router(backtest.router)
        app.include_router(trading.router)
        app.include_router(copying.router)
    app.include_router(stream.router)

    # Dashboard (static single-page UI).
    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

        @app.get("/dashboard", include_in_schema=False)
        async def dashboard() -> FileResponse:
            return FileResponse(STATIC_DIR / "index.html")

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse(url="/dashboard")

    @app.get("/info", tags=["health"])
    async def info() -> dict:
        return {
            "name": "PolyFlow",
            "version": "0.1.0",
            "mode": "fixtures" if settings.use_fixtures else "public-data-paper",
            "docs": "/docs",
            "dashboard": "/dashboard",
        }

    return app


app = create_app()
