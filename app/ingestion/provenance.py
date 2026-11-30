"""Keep live and synthetic datasets from silently sharing one database."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.evidence import DataState
from app.db.models import Market


async def ensure_source(session: AsyncSession) -> str:
    source = "synthetic" if settings.use_fixtures else "polymarket"
    row = await session.get(DataState, "source")
    if row is None:
        count = (await session.execute(select(func.count()).select_from(Market))).scalar_one()
        if count:
            raise RuntimeError(
                "Unlabelled existing database: verify provenance or use a fresh database"
            )
        row = DataState(key="source", value={"source": source})
        session.add(row)
        await session.commit()
    if row.value.get("source") != source:
        raise RuntimeError(
            "Database data source differs from configuration; use a separate database"
        )
    return source
