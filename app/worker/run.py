"""Worker entrypoint: runs the pipeline scheduler + live price streamer.

Usage:
    python -m app.worker.run            # run scheduler + streamer forever
    python -m app.worker.run --once     # run one full pipeline cycle and exit
"""

from __future__ import annotations

import asyncio
import signal
import sys

from app.config import settings
from app.db.session import init_db
from app.logging import configure_logging, get_logger
from app.worker import pipeline

log = get_logger(__name__)


async def _run_once() -> None:
    if settings.is_sqlite:
        await init_db()
    result = await pipeline.run_full_cycle()
    log.info("Single cycle finished: %s", result)


async def _run_forever() -> None:
    if settings.is_sqlite:
        await init_db()

    stop = asyncio.Event()

    from types import SimpleNamespace

    from app.main import _start_in_process_worker

    app = SimpleNamespace(state=SimpleNamespace())
    tasks = await _start_in_process_worker(stop, app)
    scheduler = app.state.scheduler

    # Graceful shutdown on SIGINT/SIGTERM (POSIX); on Windows rely on KeyboardInterrupt.
    loop = asyncio.get_running_loop()
    for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows
            pass

    waiter = asyncio.create_task(stop.wait())
    try:
        if settings.alpha_enabled and not settings.use_fixtures:
            recorders = [t for t in tasks if t.get_name() == "market-recorder"]
            done, _ = await asyncio.wait([waiter, *recorders], return_when=asyncio.FIRST_COMPLETED)
            if waiter not in done:
                for task in done:
                    task.result()
                raise RuntimeError("Market recorder stopped; restarting worker is required")
        else:
            await waiter
    finally:
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        log.info("Shutting down worker...")
        scheduler.shutdown(wait=False)
        stop.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def main() -> None:
    configure_logging()
    once = "--once" in sys.argv
    try:
        asyncio.run(_run_once() if once else _run_forever())
    except KeyboardInterrupt:
        log.info("Interrupted; exiting.")


if __name__ == "__main__":
    main()
