"""Recording cannot report success after losing its persistence worker."""

import asyncio
import json

import pytest

from app.alpha.feed import finish_writer
from research import record_sports


async def test_writer_shutdown_waits_for_persistence():
    queue = asyncio.Queue()
    await queue.put("observation")
    saved = []

    async def writer():
        saved.append(await queue.get())
        await asyncio.sleep(0)
        queue.task_done()
        await asyncio.Event().wait()

    task = asyncio.create_task(writer())
    await finish_writer(queue, task)
    assert saved == ["observation"]
    assert task.cancelled()


async def test_writer_failure_during_drain_is_not_hidden():
    queue = asyncio.Queue()
    await queue.put("observation")

    async def writer():
        await queue.get()
        raise OSError("database write failed")

    with pytest.raises(OSError, match="database write failed"):
        await finish_writer(queue, asyncio.create_task(writer()))


async def test_writer_drain_timeout_is_not_success():
    queue = asyncio.Queue()
    await queue.put("observation")
    task = asyncio.create_task(asyncio.Event().wait())
    with pytest.raises(TimeoutError, match="did not drain"):
        await finish_writer(queue, task, timeout=0.01)
    assert task.cancelled()


async def test_failed_capture_persists_failure_receipt(tmp_path, monkeypatch):
    async def fail(*args):
        raise OSError("database write failed")

    monkeypatch.setattr(record_sports, "capture", fail)
    with pytest.raises(OSError, match="database write failed"):
        await record_sports.record(tmp_path, 1, 3)
    receipt = json.loads((tmp_path / "recording-status.json").read_text())
    assert receipt["stage"] == "failed"
    assert not receipt["orders_enabled"]
    assert "database_sha256" not in receipt


async def test_recorder_does_not_reconnect_after_writer_failure(monkeypatch):
    import websockets

    from app.alpha import feed
    from app.db.base import utcnow

    monkeypatch.setattr(feed.settings, "use_fixtures", False)
    monkeypatch.setattr(feed.settings, "alpha_enabled", True)
    updates = []

    async def universe():
        return {"a": {"market": "m", "outcome": "Yes", "category": "Sports"}}

    async def health(name, **detail):
        updates.append(detail)

    class FailedSession:
        async def __aenter__(self):
            raise OSError("disk unavailable")

        async def __aexit__(self, *args):
            pass

    class Socket:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def send(self, message):
            pass

        async def recv(self):
            await asyncio.sleep(0.01)
            return json.dumps(
                dict(
                    event_type="book",
                    asset_id="a",
                    market="m",
                    timestamp=str(int(utcnow().timestamp() * 1000)),
                    bids=[dict(price=0.4, size=100)],
                    asks=[dict(price=0.5, size=100)],
                )
            )

    monkeypatch.setattr(feed, "universe", universe)
    monkeypatch.setattr(feed, "feed_update", health)
    monkeypatch.setattr(feed, "SessionLocal", FailedSession)
    monkeypatch.setattr(websockets, "connect", lambda *args, **kwargs: Socket())
    with pytest.raises(OSError, match="disk unavailable"):
        await asyncio.wait_for(feed.run_recorder(asyncio.Event()), 2)
    assert updates[-1]["status"] == "API ERROR"
    assert not any(u["status"] == "STOPPED" for u in updates)
