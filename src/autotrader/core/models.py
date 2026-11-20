"""Durable signal, approval, broker, and audit records."""

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from autotrader.core.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


class TradeAction(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    PPB = "PPB"


class RunMode(StrEnum):
    DRY_RUN = "DRY_RUN"
    LIVE = "LIVE"


class ApprovalState(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    SIMULATED = "SIMULATED"


class BrokerState(StrEnum):
    BLOCKED = "BLOCKED"
    SUBMITTED = "SUBMITTED"
    OPEN = "OPEN"
    PARTIAL = "PARTIAL"
    COMPLETE = "COMPLETE"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    UNKNOWN = "UNKNOWN"


class Scanner(Base):
    __tablename__ = "scanners"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    action: Mapped[TradeAction] = mapped_column(Enum(TradeAction, native_enum=False))
    exchange: Mapped[str] = mapped_column(String(3))
    symbol_field: Mapped[str] = mapped_column(String(100), default="symbol")
    identity_fields: Mapped[list[str]] = mapped_column(JSON, default=list)
    secret_digest: Mapped[str] = mapped_column(String(64), unique=True)
    rupee_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    ppb_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    price_buffer_percent: Mapped[Decimal] = mapped_column(Numeric(6, 3), default=Decimal("0"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    live_validated: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SignalInbox(Base):
    __tablename__ = "signal_inbox"
    __table_args__ = (UniqueConstraint("scanner_id", "trading_day", "identity_digest"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    scanner_id: Mapped[UUID] = mapped_column(ForeignKey("scanners.id"), index=True)
    trading_day: Mapped[str] = mapped_column(String(10))
    identity_digest: Mapped[str] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(32))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24), default="RECEIVED")
    rejection_reason: Mapped[str | None] = mapped_column(Text)


class ProposedOrder(Base):
    __tablename__ = "proposed_orders"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    signal_id: Mapped[UUID] = mapped_column(ForeignKey("signal_inbox.id"), unique=True)
    symbol: Mapped[str] = mapped_column(String(32))
    exchange: Mapped[str] = mapped_column(String(3))
    action: Mapped[TradeAction] = mapped_column(Enum(TradeAction, native_enum=False))
    quantity: Mapped[int] = mapped_column(Integer)
    limit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    product: Mapped[str] = mapped_column(String(8), default="CNC")
    order_type: Mapped[str] = mapped_column(String(8), default="LIMIT")
    validity: Mapped[str] = mapped_column(String(8), default="DAY")
    mode: Mapped[RunMode] = mapped_column(Enum(RunMode, native_enum=False))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    approvals: Mapped[list["ApprovalRequest"]] = relationship(back_populates="order")


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("proposed_orders.id"), index=True)
    state: Mapped[ApprovalState] = mapped_column(
        Enum(ApprovalState, native_enum=False), default=ApprovalState.PENDING
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    provider_message_id: Mapped[str | None] = mapped_column(String(128), unique=True)
    callback_message_id: Mapped[str | None] = mapped_column(String(128), unique=True)
    decision_sender: Mapped[str | None] = mapped_column(String(32))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    order: Mapped[ProposedOrder] = relationship(back_populates="approvals")


class BrokerOrder(Base):
    __tablename__ = "broker_orders"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    proposed_order_id: Mapped[UUID] = mapped_column(ForeignKey("proposed_orders.id"), unique=True)
    broker_order_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    broker_tag: Mapped[str] = mapped_column(String(20), unique=True)
    state: Mapped[BrokerState] = mapped_column(Enum(BrokerState, native_enum=False))
    filled_quantity: Mapped[int] = mapped_column(Integer, default=0)
    pending_quantity: Mapped[int] = mapped_column(Integer)
    status_message: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class ExitReservation(Base):
    __tablename__ = "exit_reservations"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    proposed_order_id: Mapped[UUID] = mapped_column(ForeignKey("proposed_orders.id"), unique=True)
    exchange: Mapped[str] = mapped_column(String(3))
    symbol: Mapped[str] = mapped_column(String(32))
    reserved_quantity: Mapped[int] = mapped_column(Integer)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class BrokerCredential(Base):
    __tablename__ = "broker_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kite_user_id: Mapped[str] = mapped_column(String(32))
    encrypted_access_token: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class BrokerStatusEvent(Base):
    __tablename__ = "broker_status_events"
    __table_args__ = (UniqueConstraint("broker_order_id", "identity_digest"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    broker_order_id: Mapped[UUID] = mapped_column(ForeignKey("broker_orders.id"), index=True)
    identity_digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    filled_quantity: Mapped[int] = mapped_column(Integer)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor: Mapped[str] = mapped_column(String(100))
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    object_type: Mapped[str] = mapped_column(String(80))
    object_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class OutboxEvent(Base):
    __tablename__ = "outbox_events"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    topic: Mapped[str] = mapped_column(String(100), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
