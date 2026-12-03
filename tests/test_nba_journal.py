from copy import deepcopy

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.evidence import DataState
from app.nba.journal import export_journal, import_journal, pack, validate


def test_transfer_checksum_and_scope_are_verified_before_database_writes():
    valid = pack([dict(key="nba:f:transfer", value={"frozen_at": "original"})])
    assert validate(valid) == valid["records"]
    damaged = deepcopy(valid)
    damaged["records"][0]["value"]["frozen_at"] = "edited"
    with pytest.raises(ValueError, match="checksum"):
        validate(damaged)
    for records in [
        [dict(key="operator-token", value={})],
        valid["records"] * 2,
    ]:
        with pytest.raises(ValueError, match="Invalid"):
            validate(pack(records))


async def test_transfer_is_idempotent_preserves_values_and_rolls_back_on_conflict(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "transfer.db"))
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    original = pack([dict(key="nba:f:transfer", value={"policy": "original", "cost": 20})])
    async with sessions() as s:
        assert await import_journal(s, original) == 1
    async with sessions() as s:
        assert await import_journal(s, original) == 0
    conflict = pack(
        [
            dict(key="nba:f:aaa-new", value={"cost": 20}),
            dict(key="nba:f:transfer", value={"cost": 100}),
        ]
    )
    async with sessions() as s:
        with pytest.raises(ValueError, match="Conflicting"):
            await import_journal(s, conflict)
        await s.rollback()
    async with sessions() as s:
        assert await s.get(DataState, "nba:f:aaa-new") is None
        assert await export_journal(s) == original
    await engine.dispose()
