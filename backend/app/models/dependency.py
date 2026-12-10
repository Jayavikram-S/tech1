"""AgentDependency ORM model representing directed DAG edges between agents."""

from typing import TYPE_CHECKING
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.agent import Agent
    from app.models.workflow import Workflow


class AgentDependency(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Directed dependency edge from an upstream source agent to a downstream target agent."""

    __tablename__ = "agent_dependencies"
    __table_args__ = (
        UniqueConstraint(
            "workflow_id",
            "source_agent_id",
            "target_agent_id",
            name="uq_workflow_agent_dependency",
        ),
        CheckConstraint("source_agent_id != target_agent_id", name="no_self_dependency"),
        Index("ix_agent_deps_workflow_active", "workflow_id", "is_active"),
    )

    workflow_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workflows.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    source_agent_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_agent_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dependency_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="hard",
        index=True,
    )
    condition: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    workflow: Mapped["Workflow | None"] = relationship(back_populates="dependencies")
    source_agent: Mapped["Agent"] = relationship(
        back_populates="dependencies_as_source",
        foreign_keys=[source_agent_id],
    )
    target_agent: Mapped["Agent"] = relationship(
        back_populates="dependencies_as_target",
        foreign_keys=[target_agent_id],
    )
