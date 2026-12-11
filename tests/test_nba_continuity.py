import os
import sys
import time
from datetime import UTC, datetime, timedelta

import pytest

from app.nba import continuity, worker

NOW = datetime(2026, 12, 3, 1, 35, tzinfo=UTC)


def test_gap_recovery_preserves_last_success_and_network_cause():
    state = continuity.update(None, NOW)
    state = continuity.update(state, NOW + timedelta(minutes=1), "DNS unavailable")
    state = continuity.update(state, NOW + timedelta(minutes=3), "DNS unavailable")
    assert state["last_success_at"] == NOW.isoformat()
    assert state["active_gap"]["first_detected_at"] == (NOW + timedelta(minutes=1)).isoformat()
    state = continuity.update(state, NOW + timedelta(minutes=8))
    assert state["active_gap"] is None and len(state["gaps"]) == 1
    assert state["gaps"][0]["reason"] == "DNS unavailable"
    silent = continuity.update(state, NOW + timedelta(minutes=12))
    assert len(silent["gaps"]) == 2


def test_failed_capture_records_reason_without_backdating_or_modifying_entries():
    slate = {"games": {"one": {"game": {"at": "2026-12-03T02:00:00Z"}}}}
    changed = continuity.failed_windows(slate, NOW, "Network unavailable")
    assert changed["games"]["one"]["window_attempt"]["baseline_reason"] == "Network unavailable"
    assert "window_attempt" not in slate["games"]["one"]
    assert continuity.failed_windows(slate, NOW + timedelta(hours=1), "late") == slate


def test_health_rejects_old_future_and_other_process_heartbeats(tmp_path):
    worker.atomic_json(tmp_path / "worker-state.json", {"run_id": "one", "status": "RUNNING"})
    for run_id, at in [("one", 40), ("one", 101), ("other", 99)]:
        worker.atomic_json(tmp_path / "worker-heartbeat.json", {"run_id": run_id, "at": at})
        assert worker.recorder_health(tmp_path, now=100)["status"] == "NOT RECORDING"
    worker.atomic_json(tmp_path / "worker-heartbeat.json", {"run_id": "one", "at": 99})
    assert worker.recorder_health(tmp_path, now=100)["status"] == "RUNNING"


@pytest.mark.parametrize("failure", ["crash", "stall"])
def test_supervisor_restarts_real_failed_child_and_prevents_duplicate_owner(tmp_path, failure):
    child = tmp_path / "child.py"
    child.write_text(
        """import json, os, pathlib, time
root=pathlib.Path(os.environ['POLYFLOW_NBA_ARCHIVE_DIR'])
path=root/'worker-heartbeat.json'
path.write_text(json.dumps({'at':time.time(),'run_id':os.environ['POLYFLOW_NBA_WORKER_RUN_ID']}))
"""
        + ("raise SystemExit(7)\n" if failure == "crash" else "time.sleep(30)\n")
    )
    deadline = time.monotonic() + 5
    duplicate_checked = False
    pids = set()

    def stop():
        nonlocal duplicate_checked
        state = worker.read_json(tmp_path / "worker-state.json")
        if state.get("child_pid") and not duplicate_checked:
            with pytest.raises(RuntimeError, match="already owns"):
                worker.supervise(tmp_path, stop=lambda: True)
            duplicate_checked = True
        if state.get("child_pid"):
            pids.add(state["child_pid"])
        return len(pids) >= 2 or time.monotonic() > deadline

    worker.supervise(
        tmp_path, [sys.executable, str(child)], stop=stop, poll_seconds=0.05, stale_seconds=0.3
    )
    state = worker.read_json(tmp_path / "worker-state.json")
    assert duplicate_checked and state["restarts"] >= 1 and len(pids) == 2
    assert ("heartbeat" if failure == "stall" else "exited") in state["last_restart_reason"]
    with pytest.raises(ProcessLookupError):
        os.kill(state["child_pid"], 0)


async def test_external_worker_removes_nba_jobs_from_general_scheduler(monkeypatch):
    from app.worker import scheduler

    monkeypatch.setattr(scheduler.settings, "nba_enabled", True)
    monkeypatch.setattr(scheduler.settings, "nba_external_worker", True)
    general = scheduler.build_scheduler()
    assert not any(j.id.startswith("nba_") for j in general.get_jobs())
    dedicated = scheduler.AsyncIOScheduler(timezone="UTC")
    scheduler.add_nba_jobs(dedicated)
    assert {j.id for j in dedicated.get_jobs()} == {
        "nba_research",
        "nba_settlements",
        "nba_official_report",
        "nba_player_roles",
    }


async def test_collection_timeout_recovers_and_leaves_existing_journal_untouched(monkeypatch):
    from app.db.evidence import DataState
    from app.db.session import SessionLocal
    from app.nba import service

    monkeypatch.setattr(service.settings, "nba_enabled", True)
    monkeypatch.setattr(service.settings, "use_fixtures", False)
    monkeypatch.setattr(service, "utcnow", lambda: NOW)

    async def stalled():
        raise TimeoutError()

    monkeypatch.setattr(service, "collect", stalled)
    await service.refresh()
    async with SessionLocal() as session:
        health = (await session.get(DataState, "nba:health")).value
        assert health["status"] == "ERROR" and health["error"] == "TimeoutError"
        assert (await session.get(DataState, "nba:continuity")).value["active_gap"]
    assert not service._running.locked()
