"""Pydantic schemas for Human-in-the-Loop Approvals, Control Actions, Notifications, and Audit."""

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field


class ApprovalCreateRequest(BaseModel):
    """Request submitted by an agent or operator for human governance sign-off."""

    workflow_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    stage_key: str | None = Field(default=None, max_length=100)
    title: str = Field(..., min_length=2, max_length=200)
    description: str = Field(..., min_length=2, max_length=2000)
    action_type: Literal[
        "retry_agent",
        "approve_task",
        "critical_transition",
        "approve_architecture",
        "authorize_deploy",
    ] = "critical_transition"
    proposed_payload: dict[str, Any] = Field(default_factory=dict)


class ApprovalDecisionRequest(BaseModel):
    """Human decision payload with mandatory reason for auditability."""

    decision_notes: str = Field(..., min_length=2, max_length=1000)
    execute_on_approve: bool = True


class HumanApprovalRead(BaseModel):
    """Persisted human approval request and decision record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID | None
    agent_id: uuid.UUID | None
    task_id: uuid.UUID | None
    requested_by_id: uuid.UUID | None
    reviewed_by_id: uuid.UUID | None
    title: str
    description: str
    action_type: str
    status: str
    proposed_payload: dict[str, Any]
    decision_notes: str | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime


class HumanApprovalListResponse(BaseModel):
    """Paginated list of approval requests."""

    items: list[HumanApprovalRead]
    total: int = Field(..., ge=0)
    pending_count: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)


class ApprovalDecisionResponse(BaseModel):
    """Outcome of approving or rejecting an approval request."""

    approval: HumanApprovalRead
    executed_action: str | None = None
    downstream_status: str | None = None


class ControlReasonRequest(BaseModel):
    """Reason provided when pausing, resuming, stopping, retrying, or cancelling."""

    reason: str = Field(..., min_length=2, max_length=1000)


class HumanControlActionResponse(BaseModel):
    """Result of an authorized human control intervention."""

    action: str
    target_type: Literal["agent", "task", "workflow"]
    target_id: uuid.UUID
    status: str
    performed_by_id: uuid.UUID
    performed_by_username: str
    performed_by_role: str
    reason: str
    timestamp: datetime
    details: dict[str, Any] = Field(default_factory=dict)


class AuditRecordRead(BaseModel):
    """Human control and approval audit trail entry."""

    id: uuid.UUID
    event_type: str
    actor_id: str | None = None
    actor_username: str | None = None
    actor_role: str | None = None
    action: str
    target_type: str | None = None
    target_id: str | None = None
    decision: str | None = None
    reason: str | None = None
    agent_id: uuid.UUID | None = None
    workflow_id: uuid.UUID | None = None
    occurred_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class AuditListResponse(BaseModel):
    """Paginated audit history response."""

    items: list[AuditRecordRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)


class NotificationRead(BaseModel):
    """Persisted operator notification."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID | None
    workflow_id: uuid.UUID | None
    severity: str
    category: str
    title: str
    message: str
    is_read: bool
    read_at: datetime | None
    metadata_json: dict[str, Any]
    created_at: datetime


class NotificationListResponse(BaseModel):
    """Paginated notifications response."""

    items: list[NotificationRead]
    total: int = Field(..., ge=0)
    unread_count: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
