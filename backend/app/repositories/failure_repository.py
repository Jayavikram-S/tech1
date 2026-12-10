"""Repository layer for FailureRecord and AgentDependency queries."""

from datetime import datetime, timezone
from typing import Any
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    Agent,
    AgentDependency,
    AgentExecutionHistory,
    FailureRecord,
    Task,
    Workflow,
    WorkflowStage,
)


class FailureRepository:
    """Data-access operations for failure records, dependency edges, and detection sweeps."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_failure_by_id(self, failure_id: uuid.UUID) -> FailureRecord | None:
        return self.db.scalar(select(FailureRecord).where(FailureRecord.id == failure_id))

    def list_failures(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        workflow_id: uuid.UUID | None = None,
        agent_id: uuid.UUID | None = None,
        severity: str | None = None,
        error_code: str | None = None,
        is_resolved: bool | None = None,
        search: str | None = None,
    ) -> tuple[list[FailureRecord], int]:
        filters = []
        if workflow_id is not None:
            filters.append(FailureRecord.workflow_id == workflow_id)
        if agent_id is not None:
            filters.append(FailureRecord.agent_id == agent_id)
        if severity:
            filters.append(FailureRecord.severity == severity.strip().lower())
        if error_code:
            filters.append(FailureRecord.error_code == error_code.strip())
        if is_resolved is not None:
            filters.append(FailureRecord.is_resolved == is_resolved)
        if search and search.strip():
            term = f"%{search.strip()}%"
            filters.append(
                or_(
                    FailureRecord.error_message.ilike(term),
                    FailureRecord.root_cause.ilike(term),
                    FailureRecord.error_code.ilike(term),
                )
            )

        total = int(self.db.scalar(select(func.count(FailureRecord.id)).where(*filters)) or 0)
        stmt = (
            select(FailureRecord)
            .where(*filters)
            .order_by(FailureRecord.is_resolved.asc(), FailureRecord.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(stmt).all())
        return items, total

    def create_failure(
        self,
        *,
        workflow_id: uuid.UUID | None,
        agent_id: uuid.UUID | None,
        task_id: uuid.UUID | None,
        execution_id: uuid.UUID | None,
        severity: str,
        error_code: str,
        error_message: str,
        stack_trace: str | None = None,
        root_cause: str | None = None,
        recovery_steps: list[str] | None = None,
        impacted_agents: list[Any] | None = None,
    ) -> FailureRecord:
        record = FailureRecord(
            workflow_id=workflow_id,
            agent_id=agent_id,
            task_id=task_id,
            execution_id=execution_id,
            severity=severity,
            error_code=error_code,
            error_message=error_message,
            stack_trace=stack_trace,
            root_cause=root_cause,
            recovery_steps=recovery_steps or [],
            impacted_agents=impacted_agents or [],
            is_resolved=False,
        )
        self.db.add(record)
        self.db.flush()
        self.db.refresh(record)
        return record

    def has_unresolved_failure(
        self,
        *,
        error_code: str,
        agent_id: uuid.UUID | None = None,
        workflow_id: uuid.UUID | None = None,
        task_id: uuid.UUID | None = None,
    ) -> bool:
        filters = [
            FailureRecord.is_resolved.is_(False),
            FailureRecord.error_code == error_code,
        ]
        if agent_id is not None:
            filters.append(FailureRecord.agent_id == agent_id)
        if workflow_id is not None:
            filters.append(FailureRecord.workflow_id == workflow_id)
        if task_id is not None:
            filters.append(FailureRecord.task_id == task_id)
        return self.db.scalar(select(FailureRecord.id).where(*filters)) is not None

    def resolve_failure(
        self,
        record: FailureRecord,
        *,
        resolution_notes: str | None = None,
    ) -> FailureRecord:
        record.is_resolved = True
        record.resolved_at = datetime.now(timezone.utc)
        if resolution_notes:
            prefix = f"{record.root_cause} | " if record.root_cause else ""
            record.root_cause = f"{prefix}Resolved: {resolution_notes}"
        self.db.flush()
        self.db.refresh(record)
        return record

    def list_dependencies(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        workflow_id: uuid.UUID | None = None,
        source_agent_id: uuid.UUID | None = None,
        target_agent_id: uuid.UUID | None = None,
        dependency_type: str | None = None,
        is_active: bool | None = None,
    ) -> tuple[list[AgentDependency], int]:
        filters = []
        if workflow_id is not None:
            filters.append(AgentDependency.workflow_id == workflow_id)
        if source_agent_id is not None:
            filters.append(AgentDependency.source_agent_id == source_agent_id)
        if target_agent_id is not None:
            filters.append(AgentDependency.target_agent_id == target_agent_id)
        if dependency_type:
            filters.append(AgentDependency.dependency_type == dependency_type)
        if is_active is not None:
            filters.append(AgentDependency.is_active == is_active)

        total = int(select_count := (self.db.scalar(select(func.count(AgentDependency.id)).where(*filters)) or 0))
        stmt = (
            select(AgentDependency)
            .where(*filters)
            .order_by(AgentDependency.created_at.asc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(stmt).all())
        return items, total

    def get_agents_map(self, agent_ids: set[uuid.UUID]) -> dict[uuid.UUID, Agent]:
        if not agent_ids:
            return {}
        agents = self.db.scalars(select(Agent).where(Agent.id.in_(agent_ids))).all()
        return {a.id: a for a in agents}

    def get_running_tasks(self) -> list[Task]:
        return list(self.db.scalars(select(Task).where(Task.status == "running")).all())

    def get_failed_stages_without_failure_record(self) -> list[WorkflowStage]:
        return list(self.db.scalars(select(WorkflowStage).where(WorkflowStage.status == "failed")).all())

    def get_recent_failed_execution_counts(self, since: datetime) -> dict[uuid.UUID, int]:
        stmt = (
            select(
                AgentExecutionHistory.agent_id,
                func.count(AgentExecutionHistory.id).label("fail_count"),
            )
            .where(
                AgentExecutionHistory.status == "failed",
                AgentExecutionHistory.started_at >= since,
            )
            .group_by(AgentExecutionHistory.agent_id)
        )
        return {row.agent_id: int(row.fail_count or 0) for row in self.db.execute(stmt).all()}

    def get_active_agents(self) -> list[Agent]:
        return list(self.db.scalars(select(Agent).where(Agent.is_active.is_(True))).all())

    def get_tasks_for_workflow(self, workflow_id: uuid.UUID) -> list[Task]:
        return list(self.db.scalars(select(Task).where(Task.workflow_id == workflow_id)).all())

    def get_stages_for_workflow(self, workflow_id: uuid.UUID) -> list[WorkflowStage]:
        return list(
            self.db.scalars(
                select(WorkflowStage)
                .where(WorkflowStage.workflow_id == workflow_id)
                .order_by(WorkflowStage.stage_order.asc())
            ).all()
        )
