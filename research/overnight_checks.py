"""Run independent release checks with logs, exit codes and bounded durations."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from research.overnight import atomic, now


def run_all(out, docker=False, capture=None):
    out.mkdir(parents=True, exist_ok=True)
    results = []

    def run(name, cmd, seconds=300, extra=None):
        start = time.monotonic()
        with (out / f"{name}.log").open("w") as log:
            try:
                result = subprocess.run(
                    cmd,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=seconds,
                    env={**os.environ, **(extra or {})},
                )
                code = result.returncode
            except subprocess.TimeoutExpired:
                code = 124
            except OSError as exc:
                log.write(str(exc))
                code = 127
        row = {
            "name": name,
            "command": cmd,
            "exit_code": code,
            "elapsed_seconds": time.monotonic() - start,
            "at": now(),
            "sha": os.getenv("GITHUB_SHA", "local"),
        }
        results.append(row)
        atomic(out / "checks.json", results)
        print(json.dumps(row), flush=True)
        return code

    if docker:
        compose = ["docker", "compose", "-p", "polyflow-overnight"]
        # Only this disposable checkout receives these fixture/test settings.
        Path(".env").write_text(
            "POLYFLOW_USE_FIXTURES=true\nPOLYFLOW_TRADING_ENABLED=false\nPOLYFLOW_COPY_ENABLED=false\nPOLYFLOW_ALPHA_ENABLED=false\nPOLYFLOW_RUN_WORKER_IN_API=false\n"
        )
        try:
            ready = run(
                "docker-start",
                compose + ["up", "--build", "-d", "--wait", "--wait-timeout", "180"],
                1200,
            )
            if ready == 0:
                run(
                    "postgres-connectivity",
                    compose + ["exec", "-T", "postgres", "pg_isready", "-U", "polyflow"],
                )
                run("redis-connectivity", compose + ["exec", "-T", "redis", "redis-cli", "ping"])
                run(
                    "container-ingestion",
                    compose + ["exec", "-T", "api", "python", "-m", "app.worker.run", "--once"],
                    600,
                )
                script = (
                    "import urllib.request,json\n"
                    "base='http://127.0.0.1:8000'\n"
                    "paths=['/health/ready','/product/discover','/traders/leaderboard','/dashboard']\n"
                    "responses={p:urllib.request.urlopen(base+p,timeout=20).status "
                    "for p in paths}\n"
                    "print(json.dumps(responses))\n"
                    "assert all(v==200 for v in responses.values())\n"
                    "h=json.load(urllib.request.urlopen(base+'/health/ready',timeout=20))\n"
                    "print(json.dumps(h))\n"
                    "assert h.get('database') is True and h.get('cache') is True\n"
                )
                run("container-api-health-ranking", [sys.executable, "-c", script])
            else:
                atomic(
                    out / "docker-blocked-checks.json",
                    {
                        "status": "not_run",
                        "reason": "Docker start failed; connectivity and API checks blocked.",
                    },
                )
        finally:
            run("docker-service-logs", compose + ["logs", "--no-color"], 60)
            run("docker-cleanup", compose + ["down", "-v"], 120)
    else:
        run(
            "full-pytest",
            [sys.executable, "-m", "pytest", "-q", "--junitxml=" + str(out / "pytest.xml")],
            900,
        )
        run("ruff-lint", [sys.executable, "-m", "ruff", "check", "."])
        run("ruff-format", [sys.executable, "-m", "ruff", "format", "--check", "."])
        run("frontend", ["node", "--test", "tests/frontend/api.test.cjs"])
        migration_env = {
            "POLYFLOW_DATABASE_URL": "sqlite+aiosqlite:///" + str((out / "migration.db").resolve())
        }
        for args in (
            ["upgrade", "head"],
            ["check"],
            ["downgrade", "ff72bf6eb51c"],
            ["upgrade", "head"],
        ):
            run(
                "sqlite-migration-" + "-".join(args),
                [sys.executable, "-m", "alembic", *args],
                180,
                migration_env,
            )
        pg = os.getenv("POLYFLOW_TEST_POSTGRES_URL")
        if pg:
            for args in (
                ["upgrade", "head"],
                ["check"],
                ["downgrade", "ff72bf6eb51c"],
                ["upgrade", "head"],
            ):
                run(
                    "postgres-migration-" + "-".join(args),
                    [sys.executable, "-m", "alembic", *args],
                    180,
                    {"POLYFLOW_DATABASE_URL": pg},
                )
        else:
            results.append(
                {
                    "name": "postgres-migrations",
                    "exit_code": None,
                    "status": "skipped: service not configured",
                }
            )
        if capture:
            run(
                "real-data-ingestion-ranking",
                [
                    sys.executable,
                    "-m",
                    "research.overnight_app_smoke",
                    "--capture",
                    str(capture),
                    "--out",
                    str(out / "real-app-smoke.json"),
                ],
                300,
            )
        else:
            results.append(
                {
                    "name": "real-data-ingestion-ranking",
                    "exit_code": None,
                    "status": "skipped: no real capture supplied",
                }
            )
        # This project has no configured static type checker or frontend build.
        results.append(
            {
                "name": "typecheck-and-frontend-build",
                "exit_code": None,
                "status": "not configured in repository",
            }
        )
        run("dependency-check", [sys.executable, "-m", "pip", "check"])
    atomic(out / "checks.json", results)
    return 1 if any(r.get("exit_code") not in (0, None) for r in results) else 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--docker", action="store_true")
    p.add_argument("--capture", type=Path)
    a = p.parse_args()
    raise SystemExit(run_all(a.out, a.docker, a.capture))
