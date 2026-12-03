"""Relational tables behind the canonical model.

Core, queryable fields are typed columns; the long tail of per-category
attributes and evidence payloads stays in JSON columns, which both SQLite and
PostgreSQL store natively. Money is ``NUMERIC(18, 2)`` plus an ISO-4217 code -
never a float (D-41).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UserRow(Base, TimestampMixin):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    locale: Mapped[str] = mapped_column(String(16), nullable=False, default="en-US")
    region: Mapped[str] = mapped_column(String(8), nullable=False, default="US")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")


class PassportFactRow(Base, TimestampMixin):
    __tablename__ = "passport_facts"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    consent_scope: Mapped[str] = mapped_column(String(32), nullable=False, default="shopping")
    explicit_permission: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="user")


class MissionRow(Base, TimestampMixin):
    __tablename__ = "missions"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    brief_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    brief: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    requirement_version_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    config_version: Mapped[str] = mapped_column(String(32), nullable=False, default="ranking-2026.1")
    questions_asked: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    events: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)


class RequirementVersionRow(Base):
    __tablename__ = "requirement_versions"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    mission_id: Mapped[str] = mapped_column(ForeignKey("missions.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    criteria: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (Index("ux_requirement_versions_mission_version", "mission_id", "version", unique=True),)


class ProductRow(Base, TimestampMixin):
    __tablename__ = "products"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    brand: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class VariantRow(Base, TimestampMixin):
    __tablename__ = "variants"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    gtin: Mapped[str | None] = mapped_column(String(14), nullable=True, index=True)
    mpn: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    size: Mapped[str | None] = mapped_column(String(32), nullable=True)
    colour: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    identity_confidence: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False, default=Decimal("0"))


class OfferRow(Base, TimestampMixin):
    __tablename__ = "offers"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    variant_id: Mapped[str] = mapped_column(ForeignKey("variants.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    price_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    price_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    list_price_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    list_price_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    availability: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    condition: Mapped[str] = mapped_column(String(16), nullable=False, default="new")
    destination: Mapped[str] = mapped_column(String(8), nullable=False, default="US")
    url: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    cart_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)


class FulfillmentRow(Base, TimestampMixin):
    __tablename__ = "fulfillments"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    offer_id: Mapped[str] = mapped_column(ForeignKey("offers.id", ondelete="CASCADE"), index=True)
    method: Mapped[str] = mapped_column(String(16), nullable=False, default="standard")
    cost_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    cost_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    eta_min_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    eta_max_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    destination: Mapped[str] = mapped_column(String(8), nullable=False, default="US")


class ObservationRow(Base):
    __tablename__ = "observations"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    subject_type: Mapped[str] = mapped_column(String(16), nullable=False, default="offer")
    subject_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    uri: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    extractor: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ClaimRow(Base):
    __tablename__ = "claims"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    subject_type: Mapped[str] = mapped_column(String(16), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    attribute: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    value: Mapped[Any] = mapped_column(JSON, nullable=False)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    evidence_class: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="current")
    confidence: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_observation_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    extractor_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    extractor_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RankResultRow(Base):
    __tablename__ = "rank_results"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    mission_id: Mapped[str] = mapped_column(ForeignKey("missions.id", ondelete="CASCADE"), index=True)
    config_version: Mapped[str] = mapped_column(String(32), nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    offer_id: Mapped[str] = mapped_column(String(40), nullable=False)
    score: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    factors: Mapped[dict[str, float]] = mapped_column(JSON, nullable=False, default=dict)
    uncertainty_penalty: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False, default=Decimal("0"))
    risk_penalty: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False, default=Decimal("0"))
    missing_policy: Mapped[str] = mapped_column(String(16), nullable=False, default="neutral")
    compliant: Mapped[bool] = mapped_column(Boolean, nullable=False)
    labels: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (Index("ux_rank_results_mission_rank", "mission_id", "rank", unique=True),)


class HandoffRow(Base):
    __tablename__ = "handoffs"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    mission_id: Mapped[str] = mapped_column(ForeignKey("missions.id", ondelete="CASCADE"), index=True)
    offer_id: Mapped[str] = mapped_column(String(40), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    revalidated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    identity_checked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    destination_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ready")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


TABLES = (
    UserRow,
    PassportFactRow,
    MissionRow,
    RequirementVersionRow,
    ProductRow,
    VariantRow,
    OfferRow,
    FulfillmentRow,
    ObservationRow,
    ClaimRow,
    RankResultRow,
    HandoffRow,
)
