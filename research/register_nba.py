"""Publish a disabled NBA research report to the local model registry, never execution."""

import argparse
import asyncio
import json
from pathlib import Path

from app.alpha.feed import digest
from app.db.alpha import ModelArtifact
from app.db.session import SessionLocal


async def register(report):
    if report.get("production_promotion") is not False or report.get("teams") != 30:
        raise ValueError("Only disabled, NBA-franchise-only research reports are accepted")
    if report.get("status") != "EXPLORATORY NBA BASELINE" or not report.get("dataset_sha256"):
        raise ValueError("Missing NBA research provenance")
    artifact = dict(
        outcome_report=report,
        enabled=False,
        limitations=[
            "Historical holdout reused after excluding All-Star games; "
            "prospective validation required.",
            *report.get("limitations", []),
        ],
    )
    identity = digest(artifact)
    async with SessionLocal() as session:
        if await session.get(ModelArtifact, identity) is None:
            session.add(
                ModelArtifact(
                    id=identity,
                    name="nba_outcome_baseline",
                    category="Sports",
                    horizon=-1,
                    status="EXPLORATORY BASELINE",
                    enabled=False,
                    artifact=artifact,
                )
            )
            await session.commit()
    return identity


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("evaluation", type=Path)
    args = parser.parse_args()
    print(asyncio.run(register(json.loads(args.evaluation.read_text()))))
