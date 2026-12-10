"""Repository for centralized logs, events, and batched agent monitoring metrics."""

from datetime import datetime, timezone
from typing import Any
import uuid

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    Agent,
    AgentEvent,
    AgentExecutionHistory,
    Log,
    Task,
    Workflow,
    WorkflowStage,
)


class MonitoringRepository:
    """Data-access layer for centralized logs, events, and batched telemetry."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def existing_agent_ids(self, ids: set[uuid.UUID]) -> set[uuid.UUID]:
        if not ids:
            return set()
        return set(self.db.scalars(select(Agent.id).where(Agent.id.in_(ids))).all())

    def existing_workflow_ids(self, ids: set[uuid.UUID]) -> set[uuid.UUID]:
        if not ids:
            return set()
        return set(self.db.scalars(select(Workflow.id).where(Workflow.id.in_(ids))).all())

    def existing_task_ids(self, ids: set[uuid.UUID]) -> set[uuid.UUID]:
        if not ids:
            return set()
        return set(self.db.scalars(select(Task.id).where(Task.id.in_(ids))).all())

    def create_logs_batch(self, entries: list[dict[str, Any]]) -> list[Log]:
        created: list[Log] = []
        now = datetime.now(timezone.utc)
        for item in entries:
            log = Log(
                workflow_id=item.get("workflow_id"),
                agent_id=item.get("agent_id"),
                task_id=item.get("task_id"),
                execution_id=item.get("execution_id"),
                level=item.get("level", "INFO"),
                source=item.get("source", "system"),
                message=item["message"],
                context_data=item.get("context_data") or {},
                logged_at=item.get("logged_at") or now,
            )
            self.db.add(log)
            created.append(log)
        self.db.flush()
        for log in created:
            self.db.refresh(log)
        return created

    def list_logs(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        agent_id: uuid.UUID | None = None,
        workflow_id: uuid.UUID | None = None,
        task_id: uuid.UUID | None = None,
        level: str | None = None,
        source: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        search: str | None = None,
    ) -> tuple[list[Log], int]:
        filters = []
        if agent_id is not None:
            filters.append(Log.agent_id == agent_id)
        if workflow_id is not None:
            filters.append(Log.workflow_id == workflow_id)
        if task_id is not None:
            filters.append(Log.task_id == task_id)
        if level:
            filters.append(Log.level == level.strip().upper())
        if source:
            filters.append(Log.source == source.strip())
        if start_time is not None:
            filters.append(Log.logged_at >= start_time)
        if end_time is not None:
            filters.append(Log.logged_at <= end_time)
        if search and search.strip():
            term = f"%{search.strip()}%"
            filters.append(or_(Log.message.ilike(term), Log.source.ilike(term)))

        total = int(self.db.scalar(select(func.count(Log.id)).where(*filters)) or 0)
        stmt = (
            select(Log)
            .where(*filters)
            .order_by(Log.logged_at.desc(), Log.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(stmt).all())
        return items, total

    def list_events(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        agent_id: uuid.UUID | None = None,
        workflow_id: uuid.UUID | None = None,
        event_type: str | None = None,
        severity: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> tuple[list[AgentEvent], int]:
        filters = []
        if agent_id is not None:
            filters.append(AgentEvent.agent_id == agent_id)
        if workflow_id is not None:
            filters.append(AgentEvent.workflow_id == workflow_id)
        if event_type:
            filters.append(AgentEvent.event_type == event_type.strip())
        if severity:
            filters.append(AgentEvent.severity == severity.strip().lower())
        if start_time is not None:
            filters.append(AgentEvent.occurred_at >= start_time)
        if end_time is not None:
            filters.append(AgentEvent.occurred_at <= end_time)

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

    def record_event(
        self,
        *,
        agent_id: uuid.UUID | None,
        workflow_id: uuid.UUID | None,
        event_type: str,
        severity: str,
        payload: dict[str, Any],
        occurred_at: datetime | None = None,
    ) -> AgentEvent:
        ev = AgentEvent(
            agent_id=agent_id,
            workflow_id=workflow_id,
            event_type=event_type,
            severity=severity,
            payload=payload,
            occurred_at=occurred_at or datetime.now(timezone.utc),
        )
        self.db.add(ev)
        self.db.flush()
        self.db.refresh(ev)
        return ev

    def get_batched_execution_stats(
        self, agent_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, int]]:
        """Aggregate total, successful, and failed executions per agent in one SQL query."""
        if not agent_ids:
            return {}

        stmt = (
            select(
                AgentExecutionHistory.agent_id,
                func.count(AgentExecutionHistory.id).label("total"),
                func.sum(
                    case((AgentExecutionHistory.status == "completed", 1), else_=0)
                ).label("successful"),
                func.sum(
                    case((AgentExecutionHistory.status == "failed", 1), else_=0)
                ).label("failed"),
            )
            .where(AgentExecutionHistory.agent_id.in_(agent_ids))
            .group_by(AgentExecutionHistory.agent_id)
        )
        stats: dict[uuid.UUID, dict[str, int]] = {}
        for row in self.db.execute(stmt).all():
            stats[row.agent_id] = {
                "total": int(row.total or 0),
                "successful": int(row.successful or 0),
                "failed": int(row.failed or 0),
            }
        return stats

    def get_latest_execution_durations(
        self, agent_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, int | None]:
        """Fetch latest execution duration_ms per agent in a single batched query."""
        if not agent_ids:
            return {}

        ranked = (
            select(
                AgentExecutionHistory.agent_id.label("agent_id"),
                AgentExecutionHistory.duration_ms.label("duration_ms"),
                func.row_number()
                .over(
                    partition_by=AgentExecutionHistory.agent_id,
                    order_by=(
                        AgentExecutionHistory.started_at.desc(),
                        AgentExecutionHistory.created_at.desc(),
                    ),
                )
                .label("rn"),
            )
            .where(AgentExecutionHistory.agent_id.in_(agent_ids))
            .subquery()
        )
        stmt = select(ranked.c.agent_id, ranked.c.duration_ms).where(ranked.c.rn == 1)
        return {row.agent_id: row.duration_ms for row in self.db.execute(stmt).all()}

    def get_latest_tasks_with_progress(
        self, agent_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """Fetch the most recent task and its stage progress per agent in one batched query."""
        if not agent_ids:
            return {}

        ranked = (
            select(
                Task.id.label("task_id"),
                Task.workflow_id.label("workflow_id"),
                Task.assigned_agent_id.label("agent_id"),
                Task.title.label("title"),
                Task.status.label("status"),
                WorkflowStage.progress_percent.label("progress_percent"),
                func.row_number()
                .over(
                    partition_by=Task.assigned_agent_id,
                    order_by=(Task.created_at.desc(),),
                )
                .label("rn"),
            )
            .outerjoin(WorkflowStage, Task.stage_id == WorkflowStage.id)
            .where(Task.assigned_agent_id.in_(agent_ids))
            .subquery()
        )
        stmt = select(
            ranked.c.agent_id,
            ranked.c.task_id,
            ranked.c.workflow_id,
            ranked.c.title,
            ranked.c.status,
            ranked.c.progress_percent,
        ).where(ranked.c.rn == 1)

        latest: dict[uuid.UUID, dict[str, Any]] = {}
        for row in self.db.execute(stmt).all():
            latest[row.agent_id] = {
                "task_id": row.task_id,
                "workflow_id": row.workflow_id,
                "title": row.title,
                "status": row.status,
                "progress_percent": int(
                    row.progress_percent
                    if row.progress_percent is not None
                    else (100 if row.status == "completed" else 0)
                ),
            }
        return latest
