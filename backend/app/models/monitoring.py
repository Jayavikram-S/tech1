"""Log, AgentEvent, and FailureRecord ORM models for observability and diagnostics."""

from datetime import datetime
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from app.models.agent import Agent
    from app.models.execution import AgentExecutionHistory
    from app.models.workflow import Task, Workflow


class Log(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Centralized structured log entry emitted by agents or the orchestrator."""

    __tablename__ = "logs"
    __table_args__ = (
        Index("ix_logs_workflow_logged_at", "workflow_id", "logged_at"),
        Index("ix_logs_level_logged_at", "level", "logged_at"),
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
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="INFO", index=True)
    source: Mapped[str] = mapped_column(String(100), nullable=False, default="system", index=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    context_data: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    logged_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        index=True,
    )

    workflow: Mapped["Workflow | None"] = relationship(back_populates="logs")
    agent: Mapped["Agent | None"] = relationship(back_populates="logs")
    task: Mapped["Task | None"] = relationship(back_populates="logs")
    execution: Mapped["AgentExecutionHistory | None"] = relationship(back_populates="logs")


class AgentEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Lifecycle event stream record used for real-time timeline & WebSocket updates."""

    __tablename__ = "agent_events"
    __table_args__ = (
        Index("ix_agent_events_workflow_occurred", "workflow_id", "occurred_at"),
        Index("ix_agent_events_type_occurred", "event_type", "occurred_at"),
    )

    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workflows.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="info", index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        index=True,
    )

    agent: Mapped["Agent | None"] = relationship(back_populates="events")
    workflow: Mapped["Workflow | None"] = relationship(back_populates="events")


class FailureRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Detected failure with root-cause summary, impacted agents, and recovery steps."""

    __tablename__ = "failure_records"
    __table_args__ = (
        Index("ix_failure_records_workflow_resolved", "workflow_id", "is_resolved"),
        Index("ix_failure_records_severity_resolved", "severity", "is_resolved"),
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
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="high", index=True)
    error_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    stack_trace: Mapped[str | None] = mapped_column(Text, nullable=True)
    root_cause: Mapped[str | None] = mapped_column(Text, nullable=True)
    recovery_steps: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    impacted_agents: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    is_resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    workflow: Mapped["Workflow | None"] = relationship(back_populates="failures")
    agent: Mapped["Agent | None"] = relationship(back_populates="failures")
    task: Mapped["Task | None"] = relationship(back_populates="failures")
    execution: Mapped["AgentExecutionHistory | None"] = relationship(back_populates="failures")
