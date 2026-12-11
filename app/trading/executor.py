"""Legacy recommendation execution is retired in favor of audited paper copying."""

from app.config import settings


async def execute_recommendations(session) -> dict:
    # A recommendation confidence is not a calibrated probability or executable
    # wallet signal. Never submit live orders or fabricate a paper fill from it.
    return {
        "enabled": False,
        "mode": "off",
        "submitted": 0,
        "skipped": 0,
        "orders": [],
        "note": "Use authenticated /copy paper portfolios. Legacy recommendation execution "
        "has no verified fill/reconciliation path; live execution is unavailable.",
        "requested_mode": settings.trading_mode,
    }
