"""Periodic official book verification, independent of the streaming connection.

An unchanged exchange timestamp is preserved. REST verification proves the book
was returned at this time; it does not fabricate a market update or trade print.
"""

from app.alpha.feed import BookRecorder, universe
from app.clients.polymarket import get_client
from app.config import settings
from app.db.alpha import MarketSample, TapeEvent
from app.db.session import SessionLocal
from app.scoring.skill import utc
from app.services.health import feed_update


async def verify_books():
    if settings.use_fixtures or not settings.alpha_enabled:
        return
    try:
        meta = await universe()
        if not meta:
            return
        books = await get_client().get_books(list(meta))
        recorder = BookRecorder(meta, connection="rest-confirmation")
        count, rejected = 0, 0
        async with SessionLocal() as session:
            for book in books:
                try:
                    received = utc(book["verified_at"])
                    tape, samples = recorder.consume({**book, "event_type": "book"}, received)
                    for row in tape:
                        row["kind"] = "rest_book"
                        session.add(TapeEvent(**row))
                    for row in samples:
                        row["book"].update(
                            verified_at=book["verified_at"],
                            verification_source="official_clob_rest",
                        )
                        row["features"].update(
                            source="polymarket_official_rest",
                            version="rest-book-v1",
                            momentum=None,
                            volatility=None,
                            volume_60s=None,
                            buy_volume_60s=None,
                            sell_volume_60s=None,
                            trade_count_60s=None,
                            rolling_window_seconds=None,
                        )
                        session.add(MarketSample(**row))
                        count += 1
                except (ValueError, KeyError, TypeError):
                    rejected += 1
            await session.commit()
        await feed_update(
            "alpha_rest",
            status="CONNECTED" if count else "NO DATA",
            source="official_clob_rest",
            samples=count,
            rejected=rejected,
            tokens=len(meta),
        )
    except Exception as exc:
        await feed_update(
            "alpha_rest", status="API ERROR", source="official_clob_rest", error=str(exc)[:180]
        )
