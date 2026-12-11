"""Additive alpha data. The existing copy ledger remains the only financial book."""

from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, timestamp_column


class TapeEvent(Base):
    __tablename__ = "alpha_tape"
    __table_args__ = (Index("ix_tape_asset_source", "asset", "source_at"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    asset: Mapped[str] = mapped_column(String(80), index=True)
    market: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(32))
    source_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = timestamp_column()
    persisted_at: Mapped[datetime] = timestamp_column()
    connection: Mapped[str] = mapped_column(String(64))
    valid: Mapped[bool] = mapped_column(default=True)
    raw: Mapped[dict] = mapped_column(default=dict)


class MarketSample(Base):
    __tablename__ = "alpha_samples"
    __table_args__ = (Index("ix_sample_asset_received", "asset", "received_at"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    asset: Mapped[str] = mapped_column(String(80))
    market: Mapped[str] = mapped_column(String(80), index=True)
    outcome: Mapped[str] = mapped_column(String(128))
    category: Mapped[str] = mapped_column(String(128))
    source_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = timestamp_column()
    persisted_at: Mapped[datetime] = timestamp_column()
    connection: Mapped[str] = mapped_column(String(64))
    bid: Mapped[float] = mapped_column(Float)
    ask: Mapped[float] = mapped_column(Float)
    midpoint: Mapped[float] = mapped_column(Float)
    features: Mapped[dict] = mapped_column(default=dict)
    book: Mapped[dict] = mapped_column(default=dict)


class MarkoutAnchor(Base):
    __tablename__ = "alpha_anchors"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    asset: Mapped[str] = mapped_column(String(80), index=True)
    market: Mapped[str] = mapped_column(String(80))
    wallet: Mapped[str | None] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(128))
    side: Mapped[str] = mapped_column(String(8))
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    known_at: Mapped[datetime] = timestamp_column()
    price: Mapped[float] = mapped_column(Float)
    # Frozen only at creation, never reconstructed using later observations.
    features: Mapped[dict] = mapped_column(default=dict)


class Markout(Base):
    __tablename__ = "alpha_markouts"
    __table_args__ = (UniqueConstraint("anchor_id", "horizon", name="uq_alpha_markout"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    anchor_id: Mapped[str] = mapped_column(ForeignKey("alpha_anchors.id"), index=True)
    horizon: Mapped[int] = mapped_column(Integer)  # -1 = officially observed resolution
    target_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    known_at: Mapped[datetime] = timestamp_column()
    status: Mapped[str] = mapped_column(String(32))
    value: Mapped[float | None] = mapped_column(Float)
    executable_value: Mapped[float | None] = mapped_column(Float)
    sample_id: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[dict] = mapped_column(default=dict)


class Specialization(Base):
    __tablename__ = "alpha_specialization"
    __table_args__ = (Index("ix_special_wallet_at", "wallet", "as_of"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wallet: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(128))
    horizon: Mapped[int] = mapped_column(Integer)
    as_of: Mapped[datetime] = timestamp_column()
    version: Mapped[str] = mapped_column(String(64))
    evidence: Mapped[dict] = mapped_column(default=dict)


class AlphaDecision(Base):
    __tablename__ = "alpha_decisions"
    __table_args__ = (Index("ix_alpha_decision_at", "at"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    at: Mapped[datetime] = timestamp_column()
    market: Mapped[str] = mapped_column(String(80), index=True)
    asset: Mapped[str] = mapped_column(String(80))
    strategy: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(64))
    net_edge: Mapped[float | None] = mapped_column(Float)
    # Predictions/features/risk frozen before outcomes; results joined by ID.
    detail: Mapped[dict] = mapped_column(default=dict)


class ModelArtifact(Base):
    __tablename__ = "alpha_models"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # content digest
    name: Mapped[str] = mapped_column(String(64), index=True)
    category: Mapped[str] = mapped_column(String(128))
    horizon: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = timestamp_column()
    status: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(default=False)
    artifact: Mapped[dict] = mapped_column(default=dict)


class PaperOrderObservation(Base):
    __tablename__ = "alpha_paper_orders"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    decision_id: Mapped[str] = mapped_column(ForeignKey("alpha_decisions.id"), index=True)
    asset: Mapped[str] = mapped_column(String(80), index=True)
    side: Mapped[str] = mapped_column(String(8))
    placed_at: Mapped[datetime] = timestamp_column()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    limit_price: Mapped[float] = mapped_column(Float)
    shares: Mapped[float] = mapped_column(Float)
    queue_ahead: Mapped[float] = mapped_column(Float)
    state: Mapped[str] = mapped_column(String(32))
    detail: Mapped[dict] = mapped_column(default=dict)


class MarketDefinition(Base):
    __tablename__ = "alpha_definitions"
    market: Mapped[str] = mapped_column(String(80), primary_key=True)
    observed_at: Mapped[datetime] = timestamp_column()
    proof: Mapped[dict] = mapped_column(default=dict)


class AlphaOrder(Base):
    __tablename__ = "alpha_orders"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    decision_id: Mapped[str] = mapped_column(ForeignKey("alpha_decisions.id"), unique=True)
    follower_id: Mapped[str] = mapped_column(ForeignKey("copy_followers.id"))
    state: Mapped[str] = mapped_column(String(32))
    mode: Mapped[str] = mapped_column(String(16), default="paper")
    created_at: Mapped[datetime] = timestamp_column()
    detail: Mapped[dict] = mapped_column(default=dict)
