"""Checksum-verified transfer of NBA research evidence; conflicting records never overwrite."""

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from app.copying.service import lock
from app.db.evidence import DataState
from app.db.session import SessionLocal
from app.nba.sources import digest

PREFIXES = ("nba:f:", "nba:s:", "nba:slate:", "nba:c:")


def allowed(key):
    return (
        isinstance(key, str)
        and len(key) <= 64
        and (key.startswith(PREFIXES) or key == "nba:official")
    )


def pack(rows):
    records = sorted(rows, key=lambda r: r["key"])
    return dict(format="polyflow-nba-journal-v1", records=records, sha256=digest(records))


def validate(payload):
    records = payload.get("records")
    if payload.get("format") != "polyflow-nba-journal-v1" or not isinstance(records, list):
        raise ValueError("Unknown NBA journal format")
    if payload.get("sha256") != digest(records):
        raise ValueError("Journal checksum mismatch")
    keys = set()
    for record in records:
        key = record.get("key")
        if not allowed(key) or key in keys or not isinstance(record.get("value"), dict):
            raise ValueError("Invalid or duplicate journal record")
        keys.add(key)
    return records


async def export_journal(session):
    rows = await session.scalars(select(DataState).where(DataState.key.like("nba:%")))
    return pack([dict(key=r.key, value=r.value) for r in rows if allowed(r.key)])


async def import_journal(session, payload):
    records = validate(payload)
    await lock(session)
    added = 0
    for record in records:
        prior = await session.get(DataState, record["key"])
        if prior and prior.value != record["value"]:
            raise ValueError("Conflicting saved evidence: " + record["key"])
        if not prior:
            session.add(DataState(**record))
            added += 1
    await session.commit()
    return added


async def run(action, path):
    async with SessionLocal() as session:
        if action == "export":
            value = await export_journal(session)
            # Refuse to replace an existing transfer artifact.
            with path.open("x") as stream:
                json.dump(value, stream, allow_nan=False)
            path.chmod(0o600)
            print(f"Exported {len(value['records'])} records; SHA-256 {value['sha256']}")
        else:
            count = await import_journal(session, json.loads(path.read_text()))
            print(f"Imported {count} new records; identical evidence left unchanged")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["export", "import"])
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    asyncio.run(run(args.action, args.path))


if __name__ == "__main__":
    main()
