"""Copy-product additions; existing follower cash, positions and fills remain canonical."""

from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, timestamp_column


class TrackedTrader(Base):
    __tablename__ = "tracked_traders"
    wallet: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(32), default="DATA SYNCING")
    priority: Mapped[int] = mapped_column(Integer, default=100)
    enabled: Mapped[bool] = mapped_column(default=True)
    history_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    history_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_trade_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    detail: Mapped[dict] = mapped_column(default=dict)
    created_at: Mapped[datetime] = timestamp_column()


class TraderAllocation(Base):
    __tablename__ = "trader_allocations"
    __table_args__ = (UniqueConstraint("follower_id", "wallet", name="uq_trader_allocation"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    follower_id: Mapped[str] = mapped_column(ForeignKey("copy_followers.id"), index=True)
    wallet: Mapped[str] = mapped_column(String(64), index=True)
    capital: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")
    policy: Mapped[dict] = mapped_column(default=dict)
    started_at: Mapped[datetime] = timestamp_column()
    updated_at: Mapped[datetime] = timestamp_column()


class LeaderEvent(Base):
    __tablename__ = "leader_events"
    __table_args__ = (Index("ix_leader_wallet_time", "wallet", "event_at"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    wallet: Mapped[str] = mapped_column(String(64), index=True)
    asset: Mapped[str] = mapped_column(String(80))
    condition_id: Mapped[str] = mapped_column(String(80), index=True)
    title: Mapped[str] = mapped_column(String(512), default="")
    outcome: Mapped[str] = mapped_column(String(128), default="")
    side: Mapped[str] = mapped_column(String(8))
    price: Mapped[float] = mapped_column(Float)
    size: Mapped[float] = mapped_column(Float)
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    detected_at: Mapped[datetime] = timestamp_column()
    source: Mapped[str] = mapped_column(String(64), default="polymarket_data_api")
    raw: Mapped[dict] = mapped_column(default=dict)


class ObservedQuote(Base):
    __tablename__ = "observed_quotes"
    __table_args__ = (Index("ix_quote_asset_at", "asset", "observed_at"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asset: Mapped[str] = mapped_column(String(80))
    condition_id: Mapped[str] = mapped_column(String(80))
    quote_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = timestamp_column()
    bid: Mapped[float | None] = mapped_column(Float)
    ask: Mapped[float | None] = mapped_column(Float)
    book: Mapped[dict] = mapped_column(default=dict)
    fee: Mapped[dict | None] = mapped_column()


class EquityPoint(Base):
    __tablename__ = "copy_equity"
    __table_args__ = (Index("ix_equity_follower_at", "follower_id", "at"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    follower_id: Mapped[str] = mapped_column(ForeignKey("copy_followers.id"))
    at: Mapped[datetime] = timestamp_column()
    cash: Mapped[float] = mapped_column(Float)
    equity: Mapped[float | None] = mapped_column(Float)
    realized: Mapped[float] = mapped_column(Float)
    detail: Mapped[dict] = mapped_column(default=dict)


class ShadowObservation(Base):
    __tablename__ = "shadow_observations"
    __table_args__ = (UniqueConstraint("event_id", "horizon", name="uq_shadow_horizon"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str] = mapped_column(ForeignKey("leader_events.id"), index=True)
    horizon: Mapped[int] = mapped_column(Integer)
    observed_at: Mapped[datetime] = timestamp_column()
    detail: Mapped[dict] = mapped_column(default=dict)
