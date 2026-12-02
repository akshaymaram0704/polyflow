"""Remote-owned bounded observation run, resumable across GitHub-hosted jobs."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.scoring.skill import skill_score
from research.overnight import Run, atomic, digest, metadata, now, resume, rows_from, train_pilot
from research.overnight_benchmark import cohorts, compare, normalized_rows

MAX_STATE_BYTES = 48 * 1024 * 1024


def verify(root):
    record = json.loads((root / "checkpoint.json").read_text())
    for name, sha in record["files"].items():
        path = root / name
        if not path.resolve().is_relative_to(root.resolve()) or digest(path) != sha:
            raise ValueError("Invalid checkpoint file: " + name)
    return record


def seal(root, stage):
    r = Run(root)
    if (root / "run.json").exists():
        state = json.loads((root / "run.json").read_text())
        r.completed = len(state.get("completed_trials", []))
        r.failures = state.get("failures", [])
    r.checkpoint(stage)
    r.stop.set()


def compact(root, archive):
    """Archive and verify raw evidence before shrinking the resumable active state."""
    record = verify(root)
    if archive.resolve().is_relative_to(root.resolve()) or archive.exists():
        raise ValueError("Choose a new archive path outside the active checkpoint")
    state = json.loads((root / "run.json").read_text())
    archive.parent.mkdir(parents=True, exist_ok=True)
    temporary = archive.with_suffix(archive.suffix + ".tmp")
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for p in sorted(root.rglob("*")):
                if p.is_symlink():
                    raise ValueError("Cannot archive symlinked evidence")
                if p.is_file():
                    z.write(p, p.relative_to(root))
        with zipfile.ZipFile(temporary) as z:
            for name, expected in record["files"].items():
                if hashlib.sha256(z.read(name)).hexdigest() != expected:
                    raise ValueError("Archive verification failed: " + name)
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)
    receipt = {
        "path": str(archive),
        "file_name": archive.name,
        "sha256": digest(archive),
        "at": now(),
    }
    removal_plan = {}
    for trial in state["completed_trials"]:
        if trial in ("pilot", "first"):
            continue
        paths = list((root / "captures" / trial / "raw").glob("*.json.gz"))
        for p in paths:
            name = str(p.relative_to(root))
            if name not in record["files"] or digest(p) != record["files"][name]:
                raise ValueError("Evidence changed during archival; refusing removal")
        if paths:
            removal_plan[trial] = paths
    removed = 0
    for trial, paths in removal_plan.items():
        capture_dir = root / "captures" / trial
        for p in paths:
            removed += p.stat().st_size
            p.unlink()
        manifest_path = capture_dir / "capture-manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["raw_archive"] = receipt
        atomic(manifest_path, manifest)
    state.setdefault("archives", []).append({**receipt, "removed_active_bytes": removed})
    if state.get("early_stop", "").startswith("Checkpoint storage cap"):
        state.pop("early_stop")
    state["updated_at"] = now()
    atomic(root / "run.json", state)
    seal(root, "raw-evidence-archived-and-verified")
    return {**receipt, "removed_active_bytes": removed}


def restore(source, root):
    candidates = []
    for p in source.rglob("run.json"):
        try:
            verify(p.parent)
            d = json.loads(p.read_text())
            if d["tested_sha"] != os.getenv("GITHUB_SHA", d["tested_sha"]):
                continue
            candidates.append((d["updated_at"], p.parent))
        except (OSError, ValueError, KeyError) as exc:
            print("Rejected checkpoint:", p, str(exc), flush=True)
    if not candidates:
        raise ValueError("No valid same-commit checkpoint to restore")
    selected = max(candidates, key=lambda r: r[0])[1]
    if root.exists():
        raise ValueError("Restore destination already exists")
    shutil.copytree(selected, root)
    atomic(
        root / "restore-proof.json",
        {
            "source": str(selected),
            "restored_at": now(),
            "runner": metadata(),
            "checkpoint_sha256": digest(root / "checkpoint.json"),
        },
    )
    seal(root, "restored-on-fresh-runner")


def initialize(pilot, root):
    if root.exists():
        raise ValueError("Run already exists; use restore/resume")
    resume(pilot)
    root.mkdir(parents=True)
    shutil.copytree(pilot, root / "captures/pilot")
    started = datetime.now(UTC)
    atomic(
        root / "run.json",
        {
            "started_at": started.isoformat(),
            "updated_at": started.isoformat(),
            "deadline": (started + timedelta(hours=8)).isoformat(),
            "tested_sha": os.getenv("GITHUB_SHA", "local"),
            "runner": metadata(),
            "completed_trials": ["pilot"],
            "failures": [],
            "completed_chunks": [],
            "state_byte_limit": MAX_STATE_BYTES,
            "ranker_promoted": False,
        },
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "research.overnight",
            "capture",
            "--state",
            str(root / "captures/first"),
            "--wallets",
            "12",
            "--pages",
            "1",
        ],
        check=True,
        timeout=300,
    )
    state = json.loads((root / "run.json").read_text())
    state["completed_trials"].append("first")
    train_pilot(root / "captures/first")
    state["updated_at"] = now()
    atomic(root / "run.json", state)
    aggregate(root)
    seal(root, "full-run-initial-real-data-checkpoint")


def aggregate(root):
    state = json.loads((root / "run.json").read_text())
    rows = []
    manifests = []
    for trial in state["completed_trials"]:
        rows.extend(rows_from(root / "captures" / trial))
        manifests.append(
            json.loads((root / "captures" / trial / "capture-manifest.json").read_text())
        )
    rows, counts = normalized_rows(rows)
    packed = "".join(
        json.dumps(r, sort_keys=True) + "\n"
        for r in sorted(rows, key=lambda r: (r["known_at"], r["wallet"], r["asset"]))
    ).encode()
    (root / "dataset.jsonl.gz").write_bytes(gzip.compress(packed, mtime=0))
    summary = {
        **counts,
        "rows": len(rows),
        "traders": len({r["wallet"] for r in rows}),
        "markets": len({r["condition_id"] for r in rows}),
        "event_start": min((r["event_at"] for r in rows), default=None),
        "event_end": max((r["event_at"] for r in rows), default=None),
        "known_at_start": min((r["known_at"] for r in rows), default=None),
        "known_at_end": max((r["known_at"] for r in rows), default=None),
        "dataset_sha256": digest(root / "dataset.jsonl.gz"),
        "canonical_dataset_sha256": hashlib.sha256(packed).hexdigest(),
        "capture_count": len(state["completed_trials"]),
        "discovery_trades_read_including_recaptures": sum(m["trades_read"] for m in manifests),
        "failed_wallet_requests": sum(
            bool(w.get("failed")) for m in manifests for w in m["wallets"]
        ),
        "bounded_wallet_histories": sum(
            bool(w.get("bounded")) for m in manifests for w in m["wallets"]
        ),
    }
    atomic(root / "dataset-summary.json", summary)
    return rows


def chunk(root, label, seconds, interval, wallets, pages):
    verify(root)
    state = json.loads((root / "run.json").read_text())
    if label in state["completed_chunks"]:
        print("Already completed:", label, flush=True)
        return
    end = min(time.time() + seconds, datetime.fromisoformat(state["deadline"]).timestamp())
    run = Run(root)
    run.stage = label
    run.completed = len(state["completed_trials"])
    run.failures = state["failures"]
    run.last_checkpoint = str(root / "checkpoint.json")
    run.heartbeat()
    try:
        while time.time() < end:
            if state.get("early_stop"):
                break
            size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
            if size >= MAX_STATE_BYTES:
                state["early_stop"] = "Checkpoint storage cap reached; publish existing evidence."
                break
            attempt = state.get("capture_attempts", 0) + 1
            state["capture_attempts"] = attempt
            trial = f"{label}-{attempt:03d}"
            dest = root / "captures" / trial
            cmd = [
                sys.executable,
                "-m",
                "research.overnight",
                "capture",
                "--state",
                str(dest),
                "--wallets",
                str(wallets),
                "--pages",
                str(pages),
            ]
            begin = time.monotonic()
            (root / "logs").mkdir(exist_ok=True)
            with (root / "logs" / f"{trial}.log").open("w") as log:
                try:
                    result = subprocess.run(
                        cmd,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        timeout=min(900, max(1, end - time.time())),
                    )
                    code = result.returncode
                except subprocess.TimeoutExpired:
                    code = 124
            if code == 0:
                state["completed_trials"].append(trial)
                state["consecutive_failures"] = 0
            else:
                state["failures"].append({"trial": trial, "exit_code": code, "at": now()})
                state["consecutive_failures"] = state.get("consecutive_failures", 0) + 1
            state["updated_at"] = now()
            atomic(root / "run.json", state)
            aggregate(root)
            run.completed = len(state["completed_trials"])
            run.failures = state["failures"]
            run.checkpoint(label)
            if state.get("consecutive_failures", 0) >= 3:
                state["early_stop"] = "Three capture failures without independent progress."
                break
            # Forward observations are sampled on a fixed schedule, not repeated
            # deterministic fitting to fill time. Heartbeats continue during wait.
            wait = min(max(0, interval - (time.monotonic() - begin)), max(0, end - time.time()))
            if wait:
                run.stop.wait(wait)
        state["completed_chunks"].append(label)
        state["updated_at"] = now()
        atomic(root / "run.json", state)
        run.checkpoint(label + "-complete")
    finally:
        run.stop.set()


def report(root, out, checks, docker, phases):
    out.mkdir(parents=True, exist_ok=True)
    state = json.loads((root / "run.json").read_text())
    rows = aggregate(root)
    snapshots = cohorts(rows)
    result = compare(snapshots, root / "benchmark")
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["wallet"]].append(row)
    start = time.perf_counter()
    at = datetime.now(UTC)
    for records in grouped.values():
        skill_score(records, at)
    result["current_ranker_inference"] = {
        "traders": len(grouped),
        "elapsed_ms": (time.perf_counter() - start) * 1000,
        "includes_feature_construction": True,
        "runner": metadata(),
    }
    atomic(root / "benchmark/evaluation.json", result)
    summary = json.loads((root / "dataset-summary.json").read_text())
    elapsed = (datetime.now(UTC) - datetime.fromisoformat(state["started_at"])).total_seconds()
    complete = all(x == "success" for x in phases.split(","))
    readiness = (
        "READY FOR CODE REVIEW; predictive ranking validation incomplete"
        if checks == docker == "success" and result["status"] == "insufficient_data"
        else "READY FOR CODE REVIEW; research-only comparison"
        if checks == docker == "success"
        else "NOT READY: unresolved app verification failures"
    )
    final = {
        "run_url": (
            f"https://github.com/{os.getenv('GITHUB_REPOSITORY', 'akshaymaram0704/polyflow')}"
            f"/actions/runs/{os.getenv('GITHUB_RUN_ID', 'local')}"
        ),
        "tested_sha": state["tested_sha"],
        "actual_runtime_seconds": elapsed,
        "status": "completed" if complete else "partial: one or more collection jobs failed",
        "dataset": summary,
        "evaluation": result,
        "checks_job": checks,
        "docker_job": docker,
        "phase_results": phases,
        "readiness": readiness,
        "selected_algorithm": "current_nig90",
        "promotion": False,
        "capture_failures": state["failures"],
        "early_stop": state.get("early_stop"),
        "finished_at": now(),
        "resume_command": (
            "python -m research.overnight_run restore --source downloaded-artifacts "
            "--state overnight-state && python -m research.overnight_run chunk "
            "--state overnight-state --label resumed-1 --seconds 1800 "
            "# honors the original eight-hour deadline"
        ),
        "artifact_retention": "checkpoints 3 days; morning report 14 days",
        "check_details": {
            str(p): json.loads(p.read_text())
            for p in Path("downloaded-checks").rglob("checks.json")
        },
    }
    atomic(out / "morning-report.json", final)
    text = f"""# PolyFlow morning report

Run: {final["run_url"]}

Tested commit: `{state["tested_sha"]}`. Status: **{final["status"]}**.
Actual run elapsed time: {elapsed / 3600:.2f} hours.
Early-stop reason: {state.get("early_stop", "none")}.

## Power independence and execution

This run used GitHub-hosted Ubuntu jobs, repository checkout and public HTTP data.
Pilot state transferred between separate hosted runners before this run. No local
terminal, Docker daemon, VPN, mounted laptop file or operator credential was used.
Every collection job is bounded below six hours; the overall data run has an
eight-hour deadline. Later jobs use declared dependencies and restore artifacts.

## Real-data coverage

{summary["rows"]:,} distinct observation revisions, {summary["traders"]} traders,
{summary["markets"]} markets, {summary["capture_count"]} captures.
Event range: {summary["event_start"]} to {summary["event_end"]}.
Actually known range: {summary["known_at_start"]} to {summary["known_at_end"]}.
Dataset SHA-256: `{summary["dataset_sha256"]}`.
Duplicate revisions removed: {summary["duplicate_revisions_removed"]}.
Invalid rows: {summary["invalid_rows"]}. Per-capture manifests retain trade counts,
HTTP sources, hashes, bounded-history flags, failed wallets and date ranges.
Wallet sampling reflects current activity and is not a historical investable universe.
Discovery trades downloaded (including recaptures):
{summary["discovery_trades_read_including_recaptures"]:,}.
Bounded wallet histories: {summary["bounded_wallet_histories"]};
failed wallet requests: {summary["failed_wallet_requests"]}.

## Algorithm result

Primary metric: NDCG@40. Valid snapshot rows: {len(snapshots)}.
Status: **{result["status"]}**. {result.get("reason", "")}
Final holdout: {json.dumps(result.get("final_holdout"))}.
Keep the current conservative NIG ranker. No production model was replaced.
The operational Ridge pilot reconstructs current evidence only and is not a
future-return benchmark. Missing historical order books preclude follower-return claims.

## App verification and release blockers

Checks job: **{checks}**. Docker/PostgreSQL/Redis job: **{docker}**.
Collection job outcomes: {phases}. Capture failures: {len(state["failures"])}.
Exact commands, durations, exit codes and full failure logs are in the
`app-checks` and `docker-checks` artifacts. Missing/skipped checks remain unverified.
**GitHub verdict: {readiness}.**

## Artifacts and resume

Download `state-*` artifacts from the run for raw public captures, checksummed
state, models, heartbeat and data manifest. They expire after three days.
This morning report is retained for fourteen days. Save artifacts before expiry.
{final["resume_command"]}
To explicitly authorize an additional bounded session after that deadline, run
`python -m research.overnight_run renew --state overnight-state --hours 2`,
then run the chunk command above. Completed chunks and observations are preserved.

See `docs/OVERNIGHT_PROTOCOL.md` and `docs/OVERNIGHT_RUNBOOK.md` on
`codex/overnight-ranking-2026-11-30` for reproduction commands and limitations.
"""
    (out / "MORNING_REPORT.md").write_text(text)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text)
    seal(root, "morning-report-published")
    print(json.dumps(final), flush=True)


def renew(root, hours):
    verify(root)
    state = json.loads((root / "run.json").read_text())
    state.setdefault("extensions", []).append({"at": now(), "hours": hours})
    state["deadline"] = (datetime.now(UTC) + timedelta(hours=hours)).isoformat()
    state["updated_at"] = now()
    if state.get("early_stop", "").startswith("Three capture failures"):
        state.pop("early_stop")
        state["consecutive_failures"] = 0
    atomic(root / "run.json", state)
    seal(root, "explicitly-renewed-budget")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["init", "restore", "chunk", "report", "renew", "compact"])
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--source", type=Path)
    p.add_argument("--archive", type=Path)
    p.add_argument("--if-over-mib", type=float, default=0)
    p.add_argument("--out", type=Path, default=Path("morning-report"))
    p.add_argument("--label", default="trial-1")
    p.add_argument("--seconds", type=int, default=1800)
    p.add_argument("--interval", type=int, default=600)
    p.add_argument("--wallets", type=int, default=40)
    p.add_argument("--pages", type=int, default=2)
    p.add_argument("--hours", type=float, default=2)
    p.add_argument("--checks", default="not_run")
    p.add_argument("--docker", default="not_run")
    p.add_argument("--phases", default="not_run")
    a = p.parse_args()
    if (
        not 1 <= a.seconds <= 6600
        or not 1 <= a.interval <= 1800
        or not 4 <= a.wallets <= 100
        or not 1 <= a.pages <= 10
        or not 0 < a.hours <= 8
        or a.if_over_mib < 0
    ):
        p.error("Budget bounds exceeded")
    if a.command == "init":
        initialize(a.source, a.state)
    elif a.command == "restore":
        restore(a.source, a.state)
    elif a.command == "chunk":
        chunk(a.state, a.label, a.seconds, a.interval, a.wallets, a.pages)
    elif a.command == "renew":
        renew(a.state, a.hours)
    elif a.command == "compact":
        if a.archive is None:
            p.error("compact requires --archive outside --state")
        size = sum(p.stat().st_size for p in a.state.rglob("*") if p.is_file())
        if size >= a.if_over_mib * 1024 * 1024:
            print(json.dumps(compact(a.state, a.archive)), flush=True)
        else:
            print("Compaction unnecessary: active state below threshold", flush=True)
    else:
        report(a.state, a.out, a.checks, a.docker, a.phases)


if __name__ == "__main__":
    main()
