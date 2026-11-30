"""Bounded recent trade capture with atomic best-effort public-event deduplication."""

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.clients.polymarket import get_client
from app.db.evidence import CopyAudit
from app.db.models import Market, Trade
from app.logging import get_logger
from app.scoring.skill import utc

log = get_logger(__name__)


def trade_identity(trade):
    """Public API has no log index; indistinguishable identical fills remain ambiguous."""

    def value(key):
        return trade.get(key) if isinstance(trade, dict) else getattr(trade, key)

    if not all(value(k) for k in ("tx_hash", "wallet", "asset", "timestamp", "side")):
        return None
    canonical = {k: value(k) for k in ("tx_hash", "wallet", "asset", "side")}
    canonical.update(
        price=float(value("price")),
        size=float(value("size")),
        timestamp=utc(value("timestamp")).isoformat(),
    )
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()


async def sync_trades(session, markets_limit=100, per_market=100):
    client = get_client()
    cids = list(
        (
            await session.execute(
                select(Market.condition_id)
                .where(Market.active.is_(True))
                .order_by(Market.volume.desc())
                .limit(markets_limit)
            )
        ).scalars()
    )
    insert = sqlite_insert if session.bind.dialect.name == "sqlite" else pg_insert
    inserted = 0
    for cid in cids:
        trades = await client.get_trades(condition_id=cid, limit=per_market)
        if not trades:
            continue
        hashes = {t["tx_hash"] for t in trades if t.get("tx_hash")}
        # Bounded compatibility check for pre-migration rows; no entire-history scan.
        legacy = (
            await session.execute(
                select(Trade).where(
                    Trade.condition_id == cid, Trade.event_key.is_(None), Trade.tx_hash.in_(hashes)
                )
            )
        ).scalars()
        seen = {trade_identity(t) for t in legacy}
        rows = []
        for trade in trades:
            key = trade_identity(trade)
            if not key or key in seen:
                continue
            seen.add(key)
            rows.append(
                {
                    **{
                        k: trade.get(k)
                        for k in (
                            "tx_hash",
                            "wallet",
                            "asset",
                            "outcome",
                            "side",
                            "price",
                            "size",
                            "usd_value",
                            "timestamp",
                        )
                    },
                    "condition_id": cid,
                    "event_key": key,
                }
            )
        for start in range(0, len(rows), 50):
            result = await session.execute(
                insert(Trade)
                .values(rows[start : start + 50])
                .on_conflict_do_nothing(index_elements=["event_key"])
            )
            inserted += result.rowcount
        if len(trades) >= per_market:
            session.add(
                CopyAudit(
                    action="TRADE_CAPTURE_CAP",
                    detail={
                        "condition_id": cid,
                        "limit": per_market,
                        "historical_completeness": "not guaranteed",
                    },
                )
            )
        await session.commit()
    log.info("sync_trades: inserted %d across %d markets", inserted, len(cids))
    return inserted
