"""Bounded scheduled work; research training is an explicit offline command."""

from sqlalchemy import select

from app.config import settings


def enabled():
    return settings.alpha_enabled and not settings.use_fixtures


async def alpha_definitions():
    if enabled():
        from app.alpha.feed import definitions

        await definitions()


async def alpha_labels():
    if enabled():
        from app.alpha.markouts import anchor_trades, generate_markouts

        await anchor_trades()
        await generate_markouts()


async def alpha_specializations():
    if enabled():
        from app.alpha.intelligence import historical_category_evidence, update_specializations

        await update_specializations()
        await historical_category_evidence()


async def alpha_cycle():
    if not enabled():
        return
    from app.alpha.router import evaluate_cycle

    result = await evaluate_cycle()
    if settings.alpha_paper_execute and settings.alpha_auto_paper_execute:
        from app.alpha.execution import PaperExecutionProvider
        from app.db.alpha import AlphaDecision
        from app.db.evidence import Follower
        from app.db.session import SessionLocal

        async with SessionLocal() as session:
            f = (
                await session.execute(select(Follower).order_by(Follower.created_at).limit(1))
            ).scalar_one_or_none()
            rows = list(
                (
                    await session.execute(
                        select(AlphaDecision).where(
                            AlphaDecision.id.in_(result.get("ids", [])),
                            AlphaDecision.strategy == "ARBITRAGE",
                            AlphaDecision.action == "WAIT",
                            AlphaDecision.status != "GLOBALLY PAUSED",
                        )
                    )
                ).scalars()
            )
        if f:
            for row in sorted(
                rows, key=lambda d: d.detail["edge"].get("expected_profit", 0), reverse=True
            ):
                await PaperExecutionProvider().execute(row.id, f.id)
