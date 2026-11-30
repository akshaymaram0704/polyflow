"""Register immutable research artifacts; never enables execution or live trading."""

import argparse
import asyncio
import json
from pathlib import Path

from app.alpha.feed import digest
from app.db.alpha import ModelArtifact
from app.db.base import utcnow
from app.db.session import SessionLocal


async def register(path):
    report = json.loads(Path(path).read_text())
    models = report.get("models", {})
    if not models:
        models = {"unavailable:30": {"status": "INSUFFICIENT DATA", "artifact": None}}
    saved = []
    async with SessionLocal() as session:
        for key, result in models.items():
            category, h = key.rsplit(":", 1)
            artifact = {
                "category": category,
                "horizon": int(h),
                **(result.get("artifact") or {}),
                "evaluation": result,
                "source_commit": report.get("source_commit"),
                "dataset_sha256": report.get("dataset_sha256"),
                "enabled": False,
            }
            identity = digest(artifact)
            if await session.get(ModelArtifact, identity):
                continue
            session.add(
                ModelArtifact(
                    id=identity,
                    name="markout",
                    category=category,
                    horizon=int(h),
                    created_at=utcnow(),
                    enabled=False,
                    status=result["status"],
                    artifact=artifact,
                )
            )
            saved.append(identity)
        await session.commit()
    return saved


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("evaluation")
    a = p.parse_args()
    print(json.dumps(asyncio.run(register(a.evaluation))))
