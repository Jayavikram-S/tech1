"""Repository layer for Workflows, WorkflowStages, Tasks, and AgentDependencies."""

from datetime import datetime, timezone
from typing import Any
import uuid

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AgentDependency,
    AgentExecutionHistory,
    Task,
    Workflow,
    WorkflowStage,
)
from app.orchestration.dependency_manager import DependencyEdge


class WorkflowRepository:
    """Data-access operations for workflows, stages, tasks, and dependencies."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_id(self, workflow_id: uuid.UUID) -> Workflow | None:
        stmt = (
            select(Workflow)
            .options(
                selectinload(Workflow.stages),
                selectinload(Workflow.dependencies),
            )
            .where(Workflow.id == workflow_id)
        )
        return self.db.scalar(stmt)

    def list_paginated(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        project_key: str | None = None,
        status: str | None = None,
        search: str | None = None,
    ) -> tuple[list[Workflow], int]:
        filters = []
        if project_key:
            filters.append(Workflow.project_key == project_key)
        if status:
            filters.append(Workflow.status == status)
        if search and search.strip():
            term = f"%{search.strip()}%"
            filters.append(
                or_(
                    Workflow.name.ilike(term),
                    Workflow.project_name.ilike(term),
                    Workflow.project_key.ilike(term),
                )
            )

        total = int(self.db.scalar(select(func.count(Workflow.id)).where(*filters)) or 0)
        stmt = (
            select(Workflow)
            .where(*filters)
            .order_by(Workflow.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(stmt).all())
        return items, total

    def create_workflow(
        self,
        *,
        project_key: str,
        project_name: str,
        name: str,
        description: str | None,
        stages: list[dict[str, Any]],
        edges: list[DependencyEdge],
        metadata_json: dict[str, Any],
    ) -> Workflow:
        meta = dict(metadata_json)
        meta["stage_dependencies"] = [
            {
                "source_stage_key": e.source_stage_key,
                "target_stage_key": e.target_stage_key,
                "dependency_type": e.dependency_type,
                "condition": e.condition,
            }
            for e in edges
        ]

        workflow = Workflow(
            project_key=project_key,
            project_name=project_name,
            name=name,
            description=description,
            status="pending",
            progress_percent=0,
            metadata_json=meta,
        )
        self.db.add(workflow)
        self.db.flush()

        stage_agent_map: dict[str, uuid.UUID | None] = {}
        for st in stages:
            stage = WorkflowStage(
                workflow_id=workflow.id,
                agent_id=st.get("agent_id"),
                stage_key=st["stage_key"],
                name=st["name"],
                stage_order=st["stage_order"],
                status="pending",
                progress_percent=0,
                status_summary=st.get("status_summary"),
            )
            self.db.add(stage)
            stage_agent_map[st["stage_key"]] = st.get("agent_id")

        self.db.flush()
        self._sync_agent_dependency_rows(workflow.id, stage_agent_map, edges)
        self.db.flush()
        self.db.refresh(workflow)
        return self.get_by_id(workflow.id)  # type: ignore[return-value]

    def replace_dependencies(
        self,
        workflow: Workflow,
        edges: list[DependencyEdge],
    ) -> Workflow:
        meta = dict(workflow.metadata_json or {})
        meta["stage_dependencies"] = [
            {
                "source_stage_key": e.source_stage_key,
                "target_stage_key": e.target_stage_key,
                "dependency_type": e.dependency_type,
                "condition": e.condition,
            }
            for e in edges
        ]
        workflow.metadata_json = meta

        stage_agent_map = {st.stage_key: st.agent_id for st in workflow.stages}
        self._sync_agent_dependency_rows(workflow.id, stage_agent_map, edges)
        self.db.flush()
        return self.get_by_id(workflow.id)  # type: ignore[return-value]

    def _sync_agent_dependency_rows(
        self,
        workflow_id: uuid.UUID,
        stage_agent_map: dict[str, uuid.UUID | None],
        edges: list[DependencyEdge],
    ) -> None:
        self.db.execute(delete(AgentDependency).where(AgentDependency.workflow_id == workflow_id))
        seen_pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
        for edge in edges:
            src_agent = stage_agent_map.get(edge.source_stage_key)
            tgt_agent = stage_agent_map.get(edge.target_stage_key)
            if src_agent is not None and tgt_agent is not None and src_agent != tgt_agent:
                pair = (src_agent, tgt_agent)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    self.db.add(
                        AgentDependency(
                            workflow_id=workflow_id,
                            source_agent_id=src_agent,
                            target_agent_id=tgt_agent,
                            dependency_type=edge.dependency_type,
                            condition=edge.condition,
                            is_active=True,
                        )
                    )

    def get_stage(self, workflow_id: uuid.UUID, stage_key: str) -> WorkflowStage | None:
        stmt = select(WorkflowStage).where(
            WorkflowStage.workflow_id == workflow_id,
            WorkflowStage.stage_key == stage_key,
        )
        return self.db.scalar(stmt)

    def update_stage(self, stage: WorkflowStage, **updates: Any) -> WorkflowStage:
        for key, value in updates.items():
            setattr(stage, key, value)
        self.db.flush()
        self.db.refresh(stage)
        return stage

    def update_workflow(self, workflow: Workflow, **updates: Any) -> Workflow:
        for key, value in updates.items():
            setattr(workflow, key, value)
        self.db.flush()
        return self.get_by_id(workflow.id)  # type: ignore[return-value]

    def create_task(
        self,
        *,
        workflow_id: uuid.UUID,
        stage_id: uuid.UUID,
        assigned_agent_id: uuid.UUID | None,
        title: str,
        description: str | None,
        input_payload: dict[str, Any],
        status: str = "running",
        started_at: datetime | None = None,
    ) -> Task:
        task = Task(
            workflow_id=workflow_id,
            stage_id=stage_id,
            assigned_agent_id=assigned_agent_id,
            title=title,
            description=description,
            status=status,
            input_payload=input_payload,
            started_at=started_at or datetime.now(timezone.utc),
        )
        self.db.add(task)
        self.db.flush()
        self.db.refresh(task)
        return task

    def update_task(self, task: Task, **updates: Any) -> Task:
        for key, value in updates.items():
            setattr(task, key, value)
        self.db.flush()
        self.db.refresh(task)
        return task

    def list_tasks(
        self,
        *,
        workflow_id: uuid.UUID,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
    ) -> tuple[list[Task], int]:
        filters = [Task.workflow_id == workflow_id]
        if status:
            filters.append(Task.status == status)
        total = int(self.db.scalar(select(func.count(Task.id)).where(*filters)) or 0)
        stmt = (
            select(Task)
            .where(*filters)
            .order_by(Task.created_at.asc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(stmt).all())
        return items, total

    def list_executions(
        self,
        *,
        workflow_id: uuid.UUID,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
    ) -> tuple[list[AgentExecutionHistory], int]:
        filters = [AgentExecutionHistory.workflow_id == workflow_id]
        if status:
            filters.append(AgentExecutionHistory.status == status)
        total = int(
            self.db.scalar(select(func.count(AgentExecutionHistory.id)).where(*filters)) or 0
        )
        stmt = (
            select(AgentExecutionHistory)
            .where(*filters)
            .order_by(AgentExecutionHistory.started_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(stmt).all())
        return items, total
