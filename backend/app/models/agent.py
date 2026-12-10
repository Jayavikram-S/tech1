"""Agent and AgentCapability ORM models."""

from datetime import datetime
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.dependency import AgentDependency
    from app.models.execution import AgentExecutionHistory
    from app.models.governance import CostRecord, HumanApprovalRequest
    from app.models.monitoring import AgentEvent, FailureRecord, Log
    from app.models.workflow import Task, WorkflowStage


class Agent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Registered AI agent (mock or framework-backed: LangChain, AutoGen, CrewAI)."""

    __tablename__ = "agents"
    __table_args__ = (
        Index("ix_agents_framework_status", "framework", "status"),
    )

    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    framework: Mapped[str] = mapped_column(String(50), nullable=False, default="mock", index=True)
    role: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="idle", index=True)
    version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0.0")
    endpoint_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    config_metadata: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    capabilities: Mapped[list["AgentCapability"]] = relationship(
        back_populates="agent",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    workflow_stages: Mapped[list["WorkflowStage"]] = relationship(
        back_populates="agent",
        passive_deletes=True,
    )
    tasks: Mapped[list["Task"]] = relationship(
        back_populates="assigned_agent",
        passive_deletes=True,
    )
    executions: Mapped[list["AgentExecutionHistory"]] = relationship(
        back_populates="agent",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    logs: Mapped[list["Log"]] = relationship(back_populates="agent", passive_deletes=True)
    events: Mapped[list["AgentEvent"]] = relationship(
        back_populates="agent",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    failures: Mapped[list["FailureRecord"]] = relationship(back_populates="agent", passive_deletes=True)
    cost_records: Mapped[list["CostRecord"]] = relationship(back_populates="agent", passive_deletes=True)
    approval_requests: Mapped[list["HumanApprovalRequest"]] = relationship(
        back_populates="agent",
        passive_deletes=True,
    )
    dependencies_as_source: Mapped[list["AgentDependency"]] = relationship(
        back_populates="source_agent",
        foreign_keys="AgentDependency.source_agent_id",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    dependencies_as_target: Mapped[list["AgentDependency"]] = relationship(
        back_populates="target_agent",
        foreign_keys="AgentDependency.target_agent_id",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class AgentCapability(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Normalized capability descriptor declared by an AI agent."""

    __tablename__ = "agent_capabilities"
    __table_args__ = (
        UniqueConstraint("agent_id", "capability_name", name="uq_agent_capability_name"),
    )

    agent_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    capability_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_schema: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    output_schema: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    agent: Mapped["Agent"] = relationship(back_populates="capabilities")
