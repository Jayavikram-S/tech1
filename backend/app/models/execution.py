"""AgentExecutionHistory ORM model tracking individual agent invocation attempts."""

from datetime import datetime
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from app.models.agent import Agent
    from app.models.governance import CostRecord
    from app.models.monitoring import FailureRecord, Log
    from app.models.workflow import Task, Workflow


class AgentExecutionHistory(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Audit trail of every agent execution attempt and its outcome."""

    __tablename__ = "agent_execution_history"
    __table_args__ = (
        Index("ix_exec_history_agent_status", "agent_id", "status"),
        Index("ix_exec_history_workflow_started", "workflow_id", "started_at"),
    )

    agent_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workflows.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="started", index=True)
    input_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    output_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        index=True,
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    agent: Mapped["Agent"] = relationship(back_populates="executions")
    workflow: Mapped["Workflow | None"] = relationship(back_populates="executions")
    task: Mapped["Task | None"] = relationship(back_populates="executions")
    logs: Mapped[list["Log"]] = relationship(back_populates="execution", passive_deletes=True)
    failures: Mapped[list["FailureRecord"]] = relationship(
        back_populates="execution",
        passive_deletes=True,
    )
    cost_records: Mapped[list["CostRecord"]] = relationship(
        back_populates="execution",
        passive_deletes=True,
    )
