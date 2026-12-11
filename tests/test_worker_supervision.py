"""A dead persistent recorder must fail the worker so the host can restart it."""

import asyncio
from types import SimpleNamespace

import pytest

from app.config import settings
from app.worker import run


async def test_recorder_failure_exits_and_cleans_up(monkeypatch):
    import app.main

    monkeypatch.setattr(settings, "alpha_enabled", True)
    monkeypatch.setattr(settings, "use_fixtures", False)
    closed = []

    async def no_init():
        pass

    async def start(stop, app):
        async def fail():
            raise RuntimeError("writer failed")

        app.state.scheduler = SimpleNamespace(shutdown=lambda **kw: closed.append(True))
        return [asyncio.create_task(fail(), name="market-recorder")]

    monkeypatch.setattr(run, "init_db", no_init)
    monkeypatch.setattr(app.main, "_start_in_process_worker", start)
    monkeypatch.setattr(asyncio.get_running_loop(), "add_signal_handler", lambda *a: None)
    with pytest.raises(RuntimeError, match="writer failed"):
        await run._run_forever()
    assert closed == [True]
