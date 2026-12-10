"""CostRecord, HumanApprovalRequest, and Notification ORM models."""

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from app.models.agent import Agent
    from app.models.execution import AgentExecutionHistory
    from app.models.user import User
    from app.models.workflow import Task, Workflow


class CostRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Token consumption and USD execution cost record per agent/task run."""

    __tablename__ = "cost_records"
    __table_args__ = (
        Index("ix_cost_records_workflow_recorded", "workflow_id", "recorded_at"),
        Index("ix_cost_records_agent_recorded", "agent_id", "recorded_at"),
    )

    workflow_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workflows.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agent_execution_history.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    model_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False, default="simulated")
    cost_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="simulated",
        server_default="simulated",
        index=True,
    )
    pricing_source: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="simulated_baseline_v1",
        server_default="simulated_baseline_v1",
    )
    pricing_config: Mapped[dict[str, Any]] = mapped_column(
        JSONType,
        nullable=False,
        default=dict,
    )
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6),
        nullable=False,
        default=Decimal("0.000000"),
    )
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        index=True,
    )

    workflow: Mapped["Workflow | None"] = relationship(back_populates="cost_records")
    agent: Mapped["Agent | None"] = relationship(back_populates="cost_records")
    task: Mapped["Task | None"] = relationship(back_populates="cost_records")
    execution: Mapped["AgentExecutionHistory | None"] = relationship(back_populates="cost_records")


class HumanApprovalRequest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Human-in-the-loop governance gate awaiting operator approval or rejection."""

    __tablename__ = "human_approval_requests"
    __table_args__ = (
        Index("ix_approvals_workflow_status", "workflow_id", "status"),
    )

    workflow_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workflows.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    proposed_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    decision_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    workflow: Mapped["Workflow | None"] = relationship(back_populates="approval_requests")
    agent: Mapped["Agent | None"] = relationship(back_populates="approval_requests")
    task: Mapped["Task | None"] = relationship(back_populates="approval_requests")
    requested_by: Mapped["User | None"] = relationship(
        back_populates="requested_approvals",
        foreign_keys=[requested_by_id],
    )
    reviewed_by: Mapped["User | None"] = relationship(
        back_populates="reviewed_approvals",
        foreign_keys=[reviewed_by_id],
    )


class Notification(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Operator notification generated by failures, approvals, or cost alerts."""

    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_read", "user_id", "is_read"),
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workflows.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="info", index=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="system", index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)

    user: Mapped["User | None"] = relationship(back_populates="notifications")
    workflow: Mapped["Workflow | None"] = relationship(back_populates="notifications")
