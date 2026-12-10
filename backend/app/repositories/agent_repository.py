"""Repository layer for Agent, AgentCapability, and execution telemetry persistence."""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Agent,
    AgentCapability,
    AgentEvent,
    AgentExecutionHistory,
    CostRecord,
    FailureRecord,
    Log,
    Task,
    Workflow,
)


class AgentRepository:
    """Data-access operations for registered agents and execution records."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_id(self, agent_id: uuid.UUID) -> Agent | None:
        stmt = (
            select(Agent)
            .options(selectinload(Agent.capabilities))
            .where(Agent.id == agent_id)
        )
        return self.db.scalar(stmt)

    def get_by_slug(self, slug: str) -> Agent | None:
        stmt = (
            select(Agent)
            .options(selectinload(Agent.capabilities))
            .where(Agent.slug == slug)
        )
        return self.db.scalar(stmt)

    def get_by_identifier(self, identifier: str) -> Agent | None:
        """Look up an agent by UUID string or slug."""
        try:
            parsed = uuid.UUID(str(identifier))
            found = self.get_by_id(parsed)
            if found is not None:
                return found
        except ValueError:
            pass
        return self.get_by_slug(str(identifier))

    def list_paginated(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        framework: str | None = None,
        status: str | None = None,
        role: str | None = None,
        is_active: bool | None = None,
        search: str | None = None,
    ) -> tuple[list[Agent], int]:
        filters = []
        if framework:
            filters.append(Agent.framework == framework)
        if status:
            filters.append(Agent.status == status)
        if role:
            filters.append(Agent.role == role)
        if is_active is not None:
            filters.append(Agent.is_active == is_active)
        if search and search.strip():
            term = f"%{search.strip()}%"
            filters.append(
                or_(
                    Agent.name.ilike(term),
                    Agent.slug.ilike(term),
                    Agent.role.ilike(term),
                    Agent.description.ilike(term),
                )
            )

        count_stmt = select(func.count(Agent.id)).where(*filters)
        total = int(self.db.scalar(count_stmt) or 0)

        items_stmt = (
            select(Agent)
            .options(selectinload(Agent.capabilities))
            .where(*filters)
            .order_by(Agent.created_at.asc(), Agent.name.asc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(items_stmt).all())
        return items, total

    def create(
        self,
        *,
        slug: str,
        name: str,
        framework: str,
        role: str,
        description: str | None,
        version: str,
        endpoint_ref: str | None,
        config_metadata: dict[str, Any],
        is_active: bool,
        capabilities: list[dict[str, Any]],
    ) -> Agent:
        agent = Agent(
            slug=slug,
            name=name,
            framework=framework,
            role=role,
            description=description,
            status="idle",
            version=version,
            endpoint_ref=endpoint_ref,
            config_metadata=config_metadata,
            is_active=is_active,
        )
        for cap in capabilities:
            agent.capabilities.append(
                AgentCapability(
                    capability_name=cap["capability_name"],
                    description=cap.get("description"),
                    input_schema=cap.get("input_schema"),
                    output_schema=cap.get("output_schema"),
                    is_enabled=cap.get("is_enabled", True),
                )
            )
        self.db.add(agent)
        self.db.flush()
        self.db.refresh(agent)
        return agent

    def update(
        self,
        agent: Agent,
        *,
        updates: dict[str, Any],
        capabilities: list[dict[str, Any]] | None = None,
    ) -> Agent:
        for key, value in updates.items():
            setattr(agent, key, value)

        if capabilities is not None:
            agent.capabilities.clear()
            self.db.flush()
            for cap in capabilities:
                agent.capabilities.append(
                    AgentCapability(
                        capability_name=cap["capability_name"],
                        description=cap.get("description"),
                        input_schema=cap.get("input_schema"),
                        output_schema=cap.get("output_schema"),
                        is_enabled=cap.get("is_enabled", True),
                    )
                )

        self.db.flush()
        self.db.refresh(agent)
        return agent

    def deactivate(self, agent: Agent) -> Agent:
        agent.is_active = False
        agent.status = "stopped"
        self.db.flush()
        self.db.refresh(agent)
        return agent

    def delete(self, agent: Agent) -> None:
        self.db.delete(agent)
        self.db.flush()

    def workflow_exists(self, workflow_id: uuid.UUID) -> bool:
        return self.db.scalar(select(Workflow.id).where(Workflow.id == workflow_id)) is not None

    def task_exists(self, task_id: uuid.UUID) -> bool:
        return self.db.scalar(select(Task.id).where(Task.id == task_id)) is not None

    def next_attempt_number(self, agent_id: uuid.UUID, task_id: uuid.UUID | None) -> int:
        if task_id is None:
            stmt = select(func.count(AgentExecutionHistory.id)).where(
                AgentExecutionHistory.agent_id == agent_id
            )
        else:
            stmt = select(func.count(AgentExecutionHistory.id)).where(
                AgentExecutionHistory.agent_id == agent_id,
                AgentExecutionHistory.task_id == task_id,
            )
        return int(self.db.scalar(stmt) or 0) + 1

    def record_execution(
        self,
        *,
        agent: Agent,
        workflow_id: uuid.UUID | None,
        task_id: uuid.UUID | None,
        correlation_id: str,
        status: str,
        input_summary: dict[str, Any] | None,
        output_summary: dict[str, Any] | None,
        error_message: str | None,
        duration_ms: int | None,
        started_at: datetime,
        finished_at: datetime | None,
        logs: list[dict[str, Any]],
        events: list[dict[str, Any]],
        model_name: str,
        provider: str,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        cost_usd: Decimal,
        cost_type: str = "simulated",
        pricing_source: str = "simulated_baseline_v1",
        pricing_config: dict[str, Any] | None = None,
    ) -> AgentExecutionHistory:
        attempt = self.next_attempt_number(agent.id, task_id)
        execution = AgentExecutionHistory(
            agent_id=agent.id,
            workflow_id=workflow_id,
            task_id=task_id,
            correlation_id=correlation_id,
            attempt_number=attempt,
            status=status,
            input_summary=input_summary,
            output_summary=output_summary,
            error_message=error_message,
            duration_ms=duration_ms,
            started_at=started_at,
            finished_at=finished_at,
        )
        self.db.add(execution)
        self.db.flush()

        for entry in logs:
            self.db.add(
                Log(
                    workflow_id=workflow_id,
                    agent_id=agent.id,
                    task_id=task_id,
                    execution_id=execution.id,
                    level=entry.get("level", "INFO"),
                    source=entry.get("source", agent.slug),
                    message=entry.get("message", ""),
                    context_data=entry.get("context", {}),
                    logged_at=entry.get("timestamp") or datetime.now(timezone.utc),
                )
            )

        for ev in events:
            self.db.add(
                AgentEvent(
                    agent_id=agent.id,
                    workflow_id=workflow_id,
                    event_type=ev.get("event_type", "agent.event"),
                    severity=ev.get("severity", "info"),
                    payload=ev.get("payload", {}),
                    occurred_at=ev.get("timestamp") or datetime.now(timezone.utc),
                )
            )

        if total_tokens > 0 or cost_usd > Decimal("0"):
            self.db.add(
                CostRecord(
                    workflow_id=workflow_id,
                    agent_id=agent.id,
                    task_id=task_id,
                    execution_id=execution.id,
                    model_name=model_name,
                    provider=provider,
                    cost_type=cost_type,
                    pricing_source=pricing_source,
                    pricing_config=pricing_config or {},
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    cost_usd=cost_usd,
                )
            )

        if status == "failed":
            self.db.add(
                FailureRecord(
                    workflow_id=workflow_id,
                    agent_id=agent.id,
                    task_id=task_id,
                    execution_id=execution.id,
                    severity="high",
                    error_code="AGENT_EXECUTION_FAILED",
                    error_message=error_message or f"Agent '{agent.name}' failed.",
                    recovery_steps=[
                        f"Inspect logs for {agent.name}",
                        "Verify input payload and agent configuration",
                        f"Retry {agent.name}",
                    ],
                )
            )

        self.db.flush()
        self.db.refresh(execution)
        return execution

    def list_executions(
        self,
        *,
        agent_id: uuid.UUID,
        limit: int = 20,
        offset: int = 0,
        status: str | None = None,
        workflow_id: uuid.UUID | None = None,
    ) -> tuple[list[AgentExecutionHistory], int]:
        filters = [AgentExecutionHistory.agent_id == agent_id]
        if status:
            filters.append(AgentExecutionHistory.status == status)
        if workflow_id is not None:
            filters.append(AgentExecutionHistory.workflow_id == workflow_id)

        count_stmt = select(func.count(AgentExecutionHistory.id)).where(*filters)
        total = int(self.db.scalar(count_stmt) or 0)

        stmt = (
            select(AgentExecutionHistory)
            .where(*filters)
            .order_by(AgentExecutionHistory.started_at.desc(), AgentExecutionHistory.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(stmt).all())
        return items, total
