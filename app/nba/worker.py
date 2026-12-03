"""Dedicated NBA collector with a process-level stall monitor. Never places orders."""

import argparse
import asyncio
import contextlib
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path


def atomic_json(path, value):
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(value))
    temp.replace(path)


def read_json(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def recorder_health(root, *, now=None):
    root = Path(root)
    state = read_json(root / "worker-state.json")
    beat = read_json(root / "worker-heartbeat.json")
    now = time.time() if now is None else now
    age = now - beat.get("at", 0)
    fresh = state.get("run_id") == beat.get("run_id") and 0 <= age <= 30
    return {
        **state,
        "status": "RUNNING" if fresh and state.get("status") == "RUNNING" else "NOT RECORDING",
        "heartbeat_age_seconds": round(age, 1) if beat else None,
        "supervised": True,
    }


def terminate(child):
    # Only signal the process we created, never a PID read from an external file.
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def supervise(root, command=None, *, stop=None, poll_seconds=5, stale_seconds=120):
    """Restart on exit or absent event-loop heartbeat, including after waking from sleep."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    lock_file = (root / "worker.lock").open("a")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock_file.close()
        raise RuntimeError("An NBA supervisor already owns this archive") from None
    command = command or [sys.executable, "-m", "app.nba.worker", "--child"]
    state_path = root / "worker-state.json"
    old = read_json(state_path)
    state = dict(status="STARTING", restarts=old.get("restarts", 0), started_at=time.time())
    stopped = False

    def stopping(*_):
        nonlocal stopped
        stopped = True

    previous = {}
    if stop is None:
        for sig in [signal.SIGTERM, signal.SIGINT]:
            previous[sig] = signal.signal(sig, stopping)
    child = None
    try:
        while not (stopped or (stop and stop())):
            run_id = uuid.uuid4().hex
            started = time.time()
            child = subprocess.Popen(
                command,
                env={
                    **os.environ,
                    "POLYFLOW_NBA_WORKER_RUN_ID": run_id,
                    "POLYFLOW_NBA_SUPERVISOR_PID": str(os.getpid()),
                    "POLYFLOW_NBA_ARCHIVE_DIR": str(root.resolve()),
                },
            )
            state.update(status="RUNNING", run_id=run_id, child_pid=child.pid, started_at=started)
            atomic_json(state_path, state)
            reason = None
            while not (stopped or (stop and stop())):
                beat = read_json(root / "worker-heartbeat.json")
                last = beat.get("at", started) if beat.get("run_id") == run_id else started
                if child.poll() is not None:
                    reason = f"Collector exited ({child.returncode})"
                    break
                if not 0 <= time.time() - last <= stale_seconds:
                    reason = "Collector heartbeat stopped; restarting with fresh sources"
                    break
                time.sleep(poll_seconds)
            terminate(child)
            if reason:
                state.update(
                    status="RESTARTING",
                    last_restart_reason=reason,
                    last_restart_at=time.time(),
                    restarts=state["restarts"] + 1,
                )
                atomic_json(state_path, state)
                time.sleep(poll_seconds)
    finally:
        if child:
            terminate(child)
        state.update(status="STOPPED", stopped_at=time.time())
        atomic_json(state_path, state)
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        lock_file.close()


async def run_child():
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    from app.clients.polymarket import close_client
    from app.config import settings
    from app.db.session import init_db
    from app.logging import configure_logging
    from app.worker.scheduler import add_nba_jobs

    configure_logging()
    if not settings.nba_enabled or settings.use_fixtures:
        raise RuntimeError("Dedicated NBA capture requires NBA enabled and real public data")
    root = Path(settings.nba_archive_dir)
    owner = (root / "collector.lock").open("a")
    fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if settings.is_sqlite:
        await init_db()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in [signal.SIGTERM, signal.SIGINT]:
        loop.add_signal_handler(sig, stop.set)
    scheduler = AsyncIOScheduler(timezone="UTC")
    add_nba_jobs(scheduler)
    scheduler.start()
    try:
        while not stop.is_set():
            if os.getppid() != int(os.environ["POLYFLOW_NBA_SUPERVISOR_PID"]):
                break
            atomic_json(
                root / "worker-heartbeat.json",
                {
                    "run_id": os.environ["POLYFLOW_NBA_WORKER_RUN_ID"],
                    "at": time.time(),
                    "pid": os.getpid(),
                },
            )
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=5)
    finally:
        scheduler.shutdown(wait=False)
        await close_client()
        owner.close()


def main():
    from app.config import settings

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        raise SystemExit(
            0 if recorder_health(settings.nba_archive_dir)["status"] == "RUNNING" else 1
        )
    if args.child:
        asyncio.run(run_child())
    else:
        if not settings.nba_enabled or settings.use_fixtures:
            raise SystemExit("Enable real-data NBA mode before starting the supervisor")
        supervise(settings.nba_archive_dir)


if __name__ == "__main__":
    main()
