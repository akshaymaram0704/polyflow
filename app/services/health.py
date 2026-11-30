"""Persist successful observations and failed attempts separately."""

from app.db.base import utcnow
from app.db.evidence import DataState
from app.db.session import SessionLocal
from app.scoring.skill import utc


async def feed_update(name, *, status, source, error=None, **detail):
    async with SessionLocal() as session:
        key = "feed:" + name
        row = await session.get(DataState, key)
        previous = row.value if row else {}
        now = utcnow()
        value = {
            **previous,
            **detail,
            "status": status,
            "source": source,
            "last_attempt": now.isoformat(),
            "error": error,
        }
        if status in ("CONNECTED", "IDLE", "COMPLETE", "PARTIAL"):
            value["last_success"] = now.isoformat()
        await session.merge(DataState(key=key, value=value, updated_at=now))
        await session.commit()


def feed_view(row, max_age=60):
    if row is None:
        return {"status": "NOT STARTED", "last_success": None, "age_seconds": None}
    data = dict(row.value)
    success = data.get("last_success")
    age = (utcnow() - utc(success)).total_seconds() if success else None
    data["age_seconds"] = age
    if (
        age is not None
        and age > max_age
        and data["status"] in ("CONNECTED", "COMPLETE", "IDLE", "PARTIAL")
    ):
        data["status"] = "STALE"
    return data
