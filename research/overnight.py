"""Checkpointed, read-only real-data operational pilot. Never promotes a model.

The ridge pilot reconstructs CURRENT descriptive trader evidence. It verifies
training/checkpoint mechanics, not future returns. Predictive evaluation is a
separate availability-gated stage; a new capture cannot be backdated.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import subprocess
import sys
import threading
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
from sklearn.linear_model import Ridge

from app.clients.polymarket import data_api_aliases
from app.scoring.skill import MODEL_VERSION, skill_score
from research.evaluate import FEATURES


def now():
    return datetime.now(UTC).isoformat()


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False))
    tmp.replace(path)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def metadata():
    return {
        k: os.getenv(k)
        for k in (
            "GITHUB_RUN_ID",
            "GITHUB_SHA",
            "GITHUB_JOB",
            "RUNNER_NAME",
            "RUNNER_ENVIRONMENT",
            "RUNNER_OS",
        )
    }


class Run:
    def __init__(self, root):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.stage = "starting"
        self.completed = 0
        self.failures = []
        self.last_checkpoint = None
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.beat, daemon=True)
        self.thread.start()

    def heartbeat(self):
        row = {
            "timestamp": now(),
            "stage": self.stage,
            "completed": self.completed,
            "failures": self.failures,
            "last_checkpoint": self.last_checkpoint,
            "runner": metadata(),
        }
        atomic(self.root / "heartbeat.json", row)
        print("HEARTBEAT " + json.dumps(row), flush=True)

    def beat(self):
        while not self.stop.wait(300):
            self.heartbeat()

    def checkpoint(self, stage):
        self.stage = stage
        self.last_checkpoint = str(self.root / "checkpoint.json")
        files = {
            str(p.relative_to(self.root)): digest(p)
            for p in self.root.rglob("*")
            if p.is_file()
            and p.name not in {"checkpoint.json", "heartbeat.json"}
            and not p.name.endswith(".tmp")
        }
        atomic(
            self.root / "checkpoint.json",
            {
                "created_at": now(),
                "stage": stage,
                "files": files,
                "runner": metadata(),
                "pid": os.getpid(),
            },
        )
        self.heartbeat()


def capture(root, wallet_limit=20, pages=2):
    run = Run(root)
    run.stage = "real-data-capture"
    run.heartbeat()
    observations = []
    requests = []
    seen = set()
    duplicates = 0
    invalid = 0
    with httpx.Client(timeout=20, headers={"User-Agent": "PolyFlow-research/0.2"}) as client:

        def get(endpoint, params):
            entry = {
                "url": "https://data-api.polymarket.com/v2/" + endpoint,
                "params": params,
                "requested_at": now(),
            }
            for attempt in range(3):
                time.sleep(0.5)
                try:
                    response = client.get(entry["url"], params=params)
                    entry["status"] = response.status_code
                    if response.status_code in (408, 429) or response.status_code >= 500:
                        time.sleep(min(10, 2**attempt))
                        continue
                    response.raise_for_status()
                    payload = response.json()
                    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                        raise ValueError("Data API v2 envelope missing")
                    entry["observed_at"] = now()
                    packed = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
                    entry["sha256"] = hashlib.sha256(packed).hexdigest()
                    raw = root / "raw" / f"{entry['sha256']}.json.gz"
                    raw.parent.mkdir(exist_ok=True)
                    if not raw.exists():
                        raw.write_bytes(gzip.compress(packed, mtime=0))
                    requests.append(entry)
                    return payload, entry["observed_at"]
                except (httpx.HTTPError, ValueError) as exc:
                    entry["error"] = str(exc)[:180]
                    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500:
                        break
                    time.sleep(2**attempt)
            requests.append(entry)
            raise RuntimeError("Public data request failed after three bounded attempts")

        trades, known = get("trades", {"limit": 1000, "taker_only": "false"})
        wallets = list(
            dict.fromkeys(
                t["proxy_wallet"].lower() for t in trades["data"] if t.get("proxy_wallet")
            )
        )[:wallet_limit]
        if len(wallets) < 4:
            raise ValueError("Real trader discovery insufficient for a training pilot")
        progress = []
        for wallet in wallets:
            cursor = None
            cursors = set()
            count = 0
            try:
                for _ in range(pages):
                    params = {
                        "user": wallet,
                        "status": "CLOSED",
                        "sort_by": "TIMESTAMP",
                        "sort_direction": "DESC",
                        "limit": 100,
                    }
                    if cursor:
                        params["cursor"] = cursor
                    payload, known = get("positions", params)
                    for raw in payload["data"]:
                        row = data_api_aliases(raw)
                        try:
                            cost = float(row["avgPrice"]) * float(row["totalBought"])
                            pnl = float(row["realizedPnl"])
                            if not math.isfinite(cost) or not math.isfinite(pnl) or cost <= 0:
                                raise ValueError("Invalid basis or PnL")
                            observation = {
                                "wallet": wallet,
                                "asset": row["asset"],
                                "condition_id": row["conditionId"],
                                "event_at": datetime.fromtimestamp(
                                    row["timestamp"], UTC
                                ).isoformat(),
                                "known_at": known,
                                "cost": cost,
                                "pnl": pnl,
                                "source": "polymarket_data_api_v2_closed_positions",
                            }
                            key = json.dumps(
                                {k: v for k, v in observation.items() if k != "known_at"},
                                sort_keys=True,
                            )
                            if key in seen:
                                duplicates += 1
                                continue
                            seen.add(key)
                            observations.append(observation)
                            count += 1
                        except (KeyError, TypeError, ValueError, OverflowError):
                            invalid += 1
                    pagination = payload.get("pagination", {})
                    if "next_cursor" not in pagination:
                        raise ValueError("Pagination proof missing")
                    cursor = pagination["next_cursor"]
                    if cursor is None:
                        break
                    if cursor in cursors or not payload["data"]:
                        raise ValueError("Cursor failed to advance")
                    cursors.add(cursor)
                progress.append({"wallet": wallet, "rows": count, "bounded": cursor is not None})
            except Exception as exc:
                run.failures.append({"wallet": wallet, "error": str(exc)[:200]})
                progress.append({"wallet": wallet, "rows": count, "failed": True})
            run.completed += 1
            # Resumable partial data is saved after every wallet. Artifact upload
            # at the workflow boundary makes this durable outside the runner.
            (root / "observations.jsonl.gz").write_bytes(
                gzip.compress(
                    "".join(json.dumps(r, sort_keys=True) + "\n" for r in observations).encode(),
                    mtime=0,
                )
            )
            atomic(
                root / "capture-manifest.json",
                {
                    "created_at": now(),
                    "source": "official Polymarket Data API v2",
                    "requests": requests,
                    "wallets": progress,
                    "rows": len(observations),
                    "trades_read": len(trades["data"]),
                    "unique_markets": len({r["condition_id"] for r in observations}),
                    "unique_traders": len({r["wallet"] for r in observations}),
                    "duplicates_removed": duplicates,
                    "invalid_rows": invalid,
                    "event_start": min((r["event_at"] for r in observations), default=None),
                    "event_end": max((r["event_at"] for r in observations), default=None),
                    "known_at_start": min((r["known_at"] for r in observations), default=None),
                    "known_at_end": max((r["known_at"] for r in observations), default=None),
                    "limitations": [
                        "Current-activity-selected wallet universe; survivor bias.",
                        "Bounded pages; incomplete wallet histories are listed.",
                        "Cumulative closed opportunities are not cash-flow returns.",
                        "Known-at is collection time, never the upstream event timestamp.",
                        "Historical books unavailable; follower returns are not estimated.",
                    ],
                },
            )
            run.checkpoint("real-data-capture")
    run.stop.set()
    if not observations:
        raise ValueError("No usable real-data observations")
    return observations


def rows_from(root):
    with gzip.open(root / "observations.jsonl.gz", "rt") as f:
        return [json.loads(line) for line in f if line.strip()]


def current_features(observations):
    grouped = defaultdict(list)
    for row in observations:
        grouped[row["wallet"]].append(row)
    at = datetime.now(UTC)
    scores = [(wallet, skill_score(rows, at)) for wallet, rows in sorted(grouped.items())]
    scores = [(w, s) for w, s in scores if s["markets"] >= 3]
    return scores


def train_pilot(root):
    scores = current_features(rows_from(root))
    if len(scores) < 4:
        raise ValueError("Fewer than four real-data trader feature rows")
    x = np.array(
        [[s[k] if s.get(k) is not None else 0 for k in FEATURES] for _, s in scores], dtype=float
    )
    y = np.array([s["posterior_mean_log_return"] for _, s in scores])
    mean = x.mean(axis=0)
    scale = x.std(axis=0)
    scale[scale == 0] = 1
    model = Ridge(alpha=10).fit((x - mean) / scale, y)
    pred = model.predict((x - mean) / scale)
    atomic(
        root / "pilot-model.json",
        {
            "purpose": (
                "Operational training and resume smoke only; reconstructs current "
                "descriptive evidence, NOT future returns."
            ),
            "predictive_validity": "NOT EVALUATED",
            "ranker_promoted": False,
            "production_ranker": MODEL_VERSION,
            "features": FEATURES,
            "wallets": [w for w, _ in scores],
            "training_matrix": x.tolist(),
            "mean": mean.tolist(),
            "scale": scale.tolist(),
            "coefficient": model.coef_.tolist(),
            "intercept": float(model.intercept_),
            "predictions": pred.tolist(),
            "dataset_sha256": digest(root / "observations.jsonl.gz"),
            "training_rows": len(scores),
            "created_at": now(),
        },
    )
    r = Run(root)
    r.checkpoint("pilot-trained")
    r.stop.set()


def resume(root):
    checkpoint = json.loads((root / "checkpoint.json").read_text())
    for name, sha in checkpoint["files"].items():
        if digest(root / name) != sha:
            raise ValueError("Checkpoint hash mismatch: " + name)
    model = json.loads((root / "pilot-model.json").read_text())
    if digest(root / "observations.jsonl.gz") != model["dataset_sha256"]:
        raise ValueError("Training dataset differs from checkpoint")
    x = np.array(model["training_matrix"])
    prediction = ((x - np.array(model["mean"])) / np.array(model["scale"])) @ np.array(
        model["coefficient"]
    ) + model["intercept"]
    if not np.allclose(prediction, model["predictions"], rtol=1e-10, atol=1e-10):
        raise ValueError("Resumed predictions do not match saved model")
    result = {
        "status": "PASSED",
        "verified_at": now(),
        "source_runner": checkpoint["runner"],
        "resume_runner": metadata(),
        "pid": os.getpid(),
        "training_rows": len(x),
        "dataset_sha256": model["dataset_sha256"],
        "maximum_prediction_difference": float(
            np.max(np.abs(prediction - np.array(model["predictions"])))
        ),
    }
    atomic(root / "resume-proof.json", result)
    print(json.dumps(result), flush=True)


def smoke(root):
    start = time.monotonic()
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "tests/test_api.py",
        "tests/test_evidence_api.py",
    ]
    with (root / "app-smoke.log").open("w") as f:
        result = subprocess.run(command, stdout=f, stderr=subprocess.STDOUT, timeout=240)
    atomic(
        root / "app-smoke.json",
        {
            "command": command,
            "exit_code": result.returncode,
            "elapsed_seconds": time.monotonic() - start,
            "data_mode": "fixtures for app mechanics; model pilot uses separate real data",
        },
    )
    if result.returncode:
        raise RuntimeError("App smoke tests failed")
    r = Run(root)
    r.checkpoint("pilot-trained-and-app-smoke-passed")
    r.stop.set()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["pilot", "resume", "capture"])
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--wallets", type=int, default=20)
    parser.add_argument("--pages", type=int, default=2)
    args = parser.parse_args()
    if not 4 <= args.wallets <= 100 or not 1 <= args.pages <= 10:
        parser.error("Wallet/page bounds exceeded")
    if args.command == "resume":
        resume(args.state)
    else:
        capture(args.state, args.wallets, args.pages)
        if args.command == "pilot":
            train_pilot(args.state)
            smoke(args.state)


if __name__ == "__main__":
    main()
