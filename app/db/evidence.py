"""Append-only observations, model snapshots and a server-owned paper ledger."""

from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, timestamp_column


class DataState(Base):
    __tablename__ = "data_state"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(default=dict)
    updated_at: Mapped[datetime] = timestamp_column()


class RealizedObservation(Base):
    __tablename__ = "realized_observations"
    __table_args__ = (Index("ix_observation_wallet_known", "wallet", "known_at"),)
    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    wallet: Mapped[str] = mapped_column(String(64), index=True)
    asset: Mapped[str] = mapped_column(String(80))
    condition_id: Mapped[str] = mapped_column(String(80))
    # A cumulative asset record can change: retain revisions and select as-of.
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    known_at: Mapped[datetime] = timestamp_column()
    cost: Mapped[float] = mapped_column(Float)
    pnl: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(64))
    raw: Mapped[dict] = mapped_column(default=dict)


class SkillSnapshot(Base):
    __tablename__ = "skill_snapshots"
    __table_args__ = (Index("ix_skill_asof", "as_of", "wallet"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wallet: Mapped[str] = mapped_column(String(64), index=True)
    as_of: Mapped[datetime] = timestamp_column()
    model_version: Mapped[str] = mapped_column(String(80))
    score: Mapped[float | None] = mapped_column(Float)
    eligible: Mapped[bool] = mapped_column(default=False)
    evidence: Mapped[dict] = mapped_column(default=dict)


class Follower(Base):
    __tablename__ = "copy_followers"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = timestamp_column()
    initial_cash: Mapped[float] = mapped_column(Float)
    cash: Mapped[float] = mapped_column(Float)
    policy: Mapped[dict] = mapped_column(default=dict)


class CopySignal(Base):
    __tablename__ = "copy_signals"
    __table_args__ = (Index("ix_copy_pending", "state", "detected_at"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    follower_id: Mapped[str] = mapped_column(ForeignKey("copy_followers.id"), index=True)
    wallet: Mapped[str] = mapped_column(String(64), index=True)
    asset: Mapped[str] = mapped_column(String(80))
    condition_id: Mapped[str] = mapped_column(String(80))
    side: Mapped[str] = mapped_column(String(8))
    leader_price: Mapped[float] = mapped_column(Float)
    leader_size: Mapped[float] = mapped_column(Float)
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    detected_at: Mapped[datetime] = timestamp_column()
    state: Mapped[str] = mapped_column(String(32), default="DETECTED")
    decision: Mapped[dict] = mapped_column(default=dict)


class CopyFill(Base):
    __tablename__ = "copy_fills"
    __table_args__ = (UniqueConstraint("signal_id", name="uq_copy_fill_signal"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    signal_id: Mapped[str] = mapped_column(ForeignKey("copy_signals.id"))
    follower_id: Mapped[str] = mapped_column(ForeignKey("copy_followers.id"), index=True)
    asset: Mapped[str] = mapped_column(String(80))
    side: Mapped[str] = mapped_column(String(8))
    shares: Mapped[float] = mapped_column(Float)
    notional: Mapped[float] = mapped_column(Float)
    fees: Mapped[float] = mapped_column(Float)
    price: Mapped[float] = mapped_column(Float)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0)
    filled_at: Mapped[datetime] = timestamp_column()


class CopyPosition(Base):
    __tablename__ = "copy_positions"
    __table_args__ = (UniqueConstraint("follower_id", "wallet", "asset", name="uq_copy_lot"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    follower_id: Mapped[str] = mapped_column(ForeignKey("copy_followers.id"), index=True)
    wallet: Mapped[str] = mapped_column(String(64))
    asset: Mapped[str] = mapped_column(String(80))
    condition_id: Mapped[str] = mapped_column(String(80), index=True)
    category: Mapped[str] = mapped_column(String(128), default="unknown")
    shares: Mapped[float] = mapped_column(Float)
    cost: Mapped[float] = mapped_column(Float)


class CopyAudit(Base):
    __tablename__ = "copy_audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    follower_id: Mapped[str | None] = mapped_column(String(64), index=True)
    signal_id: Mapped[str | None] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(64))
    detail: Mapped[dict] = mapped_column(default=dict)
    at: Mapped[datetime] = timestamp_column()


class MarketResolution(Base):
    __tablename__ = "market_resolutions"
    condition_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    winning_asset: Mapped[str] = mapped_column(String(80))
    observed_at: Mapped[datetime] = timestamp_column()
    source: Mapped[str] = mapped_column(String(64), default="polymarket_clob")
    raw: Mapped[dict] = mapped_column(default=dict)
