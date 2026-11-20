"""One-time WhatsApp approval state transitions."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from autotrader.core.models import (
    ApprovalRequest,
    ApprovalState,
    AuditEvent,
    OutboxEvent,
    ProposedOrder,
    RunMode,
)


class ApprovalError(ValueError):
    """Approval input does not match a pending request."""


def enqueue_approval(db: Session, order: ProposedOrder, expires_at: datetime) -> ApprovalRequest:
    if expires_at.tzinfo is None:
        raise ApprovalError("approval expiry must include a timezone")
    approval = ApprovalRequest(order_id=order.id, expires_at=expires_at)
    db.add(approval)
    db.flush()
    db.add(
        OutboxEvent(
            topic="whatsapp.approval.requested",
            payload={"approval_id": str(approval.id), "order_id": str(order.id)},
        )
    )
    return approval


def decide(
    db: Session,
    approval_id: UUID,
    callback_message_id: str,
    sender: str,
    approved: bool,
    now: datetime | None = None,
) -> ApprovalRequest:
    current = now or datetime.now(UTC)
    approval = db.scalar(
        select(ApprovalRequest).where(ApprovalRequest.id == approval_id).with_for_update()
    )
    if approval is None or approval.state is not ApprovalState.PENDING:
        raise ApprovalError("approval request is not pending")
    expiry = approval.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    if current >= expiry:
        approval.state = ApprovalState.EXPIRED
        approval.decided_at = current
        db.add(
            AuditEvent(
                actor="system",
                event_type="approval.expired",
                object_type="approval",
                object_id=str(approval.id),
            )
        )
        db.commit()
        raise ApprovalError("approval request has expired")
    if not callback_message_id or db.scalar(
        select(ApprovalRequest.id).where(ApprovalRequest.callback_message_id == callback_message_id)
    ):
        raise ApprovalError("callback was already consumed")

    approval.state = ApprovalState.APPROVED if approved else ApprovalState.REJECTED
    approval.callback_message_id = callback_message_id
    approval.decision_sender = sender
    approval.decided_at = current
    db.add(
        AuditEvent(
            actor=sender,
            event_type="approval.approved" if approved else "approval.rejected",
            object_type="approval",
            object_id=str(approval.id),
        )
    )
    if approved:
        order = db.get(ProposedOrder, approval.order_id)
        if order is None:
            raise ApprovalError("order terms no longer exist")
        if order.mode is RunMode.DRY_RUN:
            approval.state = ApprovalState.SIMULATED
            db.add(OutboxEvent(topic="order.simulated", payload={"order_id": str(order.id)}))
        else:
            db.add(OutboxEvent(topic="order.approved", payload={"order_id": str(order.id)}))
    db.commit()
    return approval
