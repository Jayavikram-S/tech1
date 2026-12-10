"""Repository for HumanApprovalRequest, Notification, and human-control audit records."""

from datetime import datetime, timezone
from typing import Any
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    AgentEvent,
    HumanApprovalRequest,
    Log,
    Notification,
    Task,
)


class GovernanceRepository:
    """Data-access layer for human-in-the-loop approvals, notifications, and audit history."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_approval_by_id(self, approval_id: uuid.UUID) -> HumanApprovalRequest | None:
        return self.db.get(HumanApprovalRequest, approval_id)

    def create_approval(
        self,
        *,
        workflow_id: uuid.UUID | None,
        agent_id: uuid.UUID | None,
        task_id: uuid.UUID | None,
        requested_by_id: uuid.UUID | None,
        title: str,
        description: str,
        action_type: str,
        proposed_payload: dict[str, Any],
    ) -> HumanApprovalRequest:
        req = HumanApprovalRequest(
            workflow_id=workflow_id,
            agent_id=agent_id,
            task_id=task_id,
            requested_by_id=requested_by_id,
            title=title,
            description=description,
            action_type=action_type,
            status="pending",
            proposed_payload=proposed_payload,
        )
        self.db.add(req)
        self.db.flush()
        self.db.refresh(req)
        return req

    def list_approvals(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        workflow_id: uuid.UUID | None = None,
        agent_id: uuid.UUID | None = None,
    ) -> tuple[list[HumanApprovalRequest], int, int]:
        filters = []
        if status:
            filters.append(HumanApprovalRequest.status == status)
        if workflow_id is not None:
            filters.append(HumanApprovalRequest.workflow_id == workflow_id)
        if agent_id is not None:
            filters.append(HumanApprovalRequest.agent_id == agent_id)

        total = int(
            self.db.scalar(select(func.count(HumanApprovalRequest.id)).where(*filters)) or 0
        )
        pending_count = int(
            self.db.scalar(
                select(func.count(HumanApprovalRequest.id)).where(
                    HumanApprovalRequest.status == "pending"
                )
            )
            or 0
        )
        stmt = (
            select(HumanApprovalRequest)
            .where(*filters)
            .order_by(HumanApprovalRequest.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(stmt).all())
        return items, total, pending_count

    def record_approval_decision(
        self,
        approval: HumanApprovalRequest,
        *,
        reviewed_by_id: uuid.UUID,
        status: str,
        decision_notes: str,
    ) -> HumanApprovalRequest:
        approval.status = status
        approval.reviewed_by_id = reviewed_by_id
        approval.decision_notes = decision_notes
        approval.decided_at = datetime.now(timezone.utc)
        self.db.flush()
        self.db.refresh(approval)
        return approval

    def create_notifications(
        self,
        *,
        user_ids: list[uuid.UUID],
        workflow_id: uuid.UUID | None,
        severity: str,
        category: str,
        title: str,
        message: str,
        metadata_json: dict[str, Any] | None = None,
    ) -> list[Notification]:
        created: list[Notification] = []
        targets: list[uuid.UUID | None] = list(user_ids) if user_ids else [None]
        for uid in targets:
            notif = Notification(
                user_id=uid,
                workflow_id=workflow_id,
                severity=severity,
                category=category,
                title=title,
                message=message,
                is_read=False,
                metadata_json=metadata_json or {},
            )
            self.db.add(notif)
            created.append(notif)
        self.db.flush()
        for n in created:
            self.db.refresh(n)
        return created

    def list_notifications(
        self,
        *,
        user_id: uuid.UUID,
        unread_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Notification], int, int]:
        base_filter = or_(Notification.user_id == user_id, Notification.user_id.is_(None))
        filters = [base_filter]
        if unread_only:
            filters.append(Notification.is_read.is_(False))

        total = int(self.db.scalar(select(func.count(Notification.id)).where(*filters)) or 0)
        unread_count = int(
            self.db.scalar(
                select(func.count(Notification.id)).where(
                    base_filter, Notification.is_read.is_(False)
                )
            )
            or 0
        )
        stmt = (
            select(Notification)
            .where(*filters)
            .order_by(Notification.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(stmt).all())
        return items, total, unread_count

    def get_notification_by_id(self, notification_id: uuid.UUID) -> Notification | None:
        return self.db.get(Notification, notification_id)

    def mark_notification_read(self, notification: Notification) -> Notification:
        notification.is_read = True
        notification.read_at = datetime.now(timezone.utc)
        self.db.flush()
        self.db.refresh(notification)
        return notification

    def get_task_by_id(self, task_id: uuid.UUID) -> Task | None:
        return self.db.get(Task, task_id)

    def record_audit_entry(
        self,
        *,
        event_type: str,
        severity: str,
        actor_id: uuid.UUID,
        actor_username: str,
        actor_role: str,
        action: str,
        target_type: str,
        target_id: str,
        reason: str,
        agent_id: uuid.UUID | None = None,
        workflow_id: uuid.UUID | None = None,
        task_id: uuid.UUID | None = None,
        decision: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> AgentEvent:
        now = datetime.now(timezone.utc)
        payload: dict[str, Any] = {
            "actor_id": str(actor_id),
            "actor_username": actor_username,
            "actor_role": actor_role,
            "action": action,
            "target_type": target_type,
            "target_id": target_id,
            "reason": reason,
        }
        if decision is not None:
            payload["decision"] = decision
        if extra:
            payload.update(extra)

        ev = AgentEvent(
            agent_id=agent_id,
            workflow_id=workflow_id,
            event_type=event_type,
            severity=severity,
            payload=payload,
            occurred_at=now,
        )
        self.db.add(ev)
        self.db.add(
            Log(
                workflow_id=workflow_id,
                agent_id=agent_id,
                task_id=task_id,
                level="INFO" if severity == "info" else "WARNING",
                source="human-control",
                message=f"[{actor_username}/{actor_role}] {action} on {target_type}:{target_id} — {reason}",
                context_data=payload,
                logged_at=now,
            )
        )
        self.db.flush()
        self.db.refresh(ev)
        return ev

    def list_audit_events(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        workflow_id: uuid.UUID | None = None,
        agent_id: uuid.UUID | None = None,
    ) -> tuple[list[AgentEvent], int]:
        audit_types = (
            "control.agent_paused",
            "control.agent_resumed",
            "control.agent_stopped",
            "control.task_retried",
            "control.workflow_cancelled",
            "approval.requested",
            "approval.approved",
            "approval.rejected",
        )
        filters = [AgentEvent.event_type.in_(audit_types)]
        if workflow_id is not None:
            filters.append(AgentEvent.workflow_id == workflow_id)
        if agent_id is not None:
            filters.append(AgentEvent.agent_id == agent_id)

        total = int(self.db.scalar(select(func.count(AgentEvent.id)).where(*filters)) or 0)
        stmt = (
            select(AgentEvent)
            .where(*filters)
            .order_by(AgentEvent.occurred_at.desc(), AgentEvent.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(stmt).all())
        return items, total
