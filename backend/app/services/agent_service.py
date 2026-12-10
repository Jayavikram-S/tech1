"""Agent management domain service coordinating PostgreSQL persistence and agent adapters."""

from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
import uuid

from app.core.exceptions import ConflictError, NotFoundError, ServiceUnavailableError
from app.core.logging import get_logger
from app.integrations.agents import (
    AgentExecutionState,
    AgentFramework,
    AgentRuntimeStatus,
    AgentTaskRequest,
    BaseAgentAdapter,
    TokenUsage,
)
from app.models import Agent
from app.monitoring.cost_calculator import CostCalculatorService
from app.repositories.agent_repository import AgentRepository
from app.schemas.agent import (
    AgentCreate,
    AgentDeleteResponse,
    AgentExecutionHistoryListResponse,
    AgentExecutionResponse,
    AgentHealthResponse,
    AgentListResponse,
    AgentStartRequest,
    AgentStatusResponse,
    AgentStopRequest,
    AgentUpdate,
)
from app.services.agent_gateway import AgentIntegrationGateway
from app.websocket.manager import WebSocketConnectionManager

logger = get_logger("nexus.agent_service")

AdapterFactory = Callable[[Agent], BaseAgentAdapter | None]


class AgentService:
    """Orchestrates CRUD, lifecycle control, status, health, and execution history for agents."""

    def __init__(
        self,
        repository: AgentRepository,
        gateway: AgentIntegrationGateway,
        *,
        adapter_factory: AdapterFactory | None = None,
        ws_manager: WebSocketConnectionManager | None = None,
        cost_calculator: CostCalculatorService | None = None,
    ) -> None:
        self.repo = repository
        self.gateway = gateway
        self._adapter_factory = adapter_factory
        self.ws_manager = ws_manager
        self.cost_calculator = cost_calculator or CostCalculatorService()

    def sync_gateway_agents_to_db(self) -> int:
        """Idempotently persist adapters already registered in the gateway into PostgreSQL."""
        created_count = 0
        for reg in self.gateway.list_agents():
            if self.repo.get_by_slug(reg.slug) is None:
                self.repo.create(
                    slug=reg.slug,
                    name=reg.agent_name,
                    framework=reg.framework.value,
                    role=reg.role,
                    description=reg.description,
                    version=reg.version,
                    endpoint_ref=None,
                    config_metadata={"runtime_agent_id": reg.agent_id},
                    is_active=True,
                    capabilities=[
                        {"capability_name": cap, "is_enabled": True}
                        for cap in reg.capabilities
                    ],
                )
                created_count += 1
        return created_count

    def _get_agent_or_404(self, identifier: str) -> Agent:
        agent = self.repo.get_by_identifier(identifier)
        if agent is None:
            raise NotFoundError(
                f"Agent '{identifier}' was not found.",
                details={"agent_id": identifier},
            )
        return agent

    def _resolve_adapter_key(self, agent: Agent) -> str | None:
        if self.gateway.registry.has(agent.slug):
            return agent.slug
        if self.gateway.registry.has(str(agent.id)):
            return str(agent.id)
        if self._adapter_factory is not None:
            adapter = self._adapter_factory(agent)
            if adapter is not None:
                self.gateway.register_agent(adapter, replace=True)
                return adapter.get_registration().slug
        return None

    def register_agent(self, payload: AgentCreate) -> Agent:
        """Register a new agent in PostgreSQL and attach a runtime adapter when available."""
        if self.repo.get_by_slug(payload.slug) is not None:
            raise ConflictError(
                f"An agent with slug '{payload.slug}' is already registered.",
                details={"slug": payload.slug},
            )

        agent = self.repo.create(
            slug=payload.slug,
            name=payload.name,
            framework=payload.framework.value,
            role=payload.role,
            description=payload.description,
            version=payload.version,
            endpoint_ref=payload.endpoint_ref,
            config_metadata=payload.config_metadata,
            is_active=payload.is_active,
            capabilities=[cap.model_dump() for cap in payload.capabilities],
        )

        if self._adapter_factory is not None and not self.gateway.registry.has(agent.slug):
            adapter = self._adapter_factory(agent)
            if adapter is not None:
                self.gateway.register_agent(adapter, replace=True)

        logger.info("Persisted agent slug=%s id=%s", agent.slug, agent.id)
        return agent

    def list_agents(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        framework: str | None = None,
        status: str | None = None,
        role: str | None = None,
        is_active: bool | None = None,
        search: str | None = None,
    ) -> AgentListResponse:
        items, total = self.repo.list_paginated(
            limit=limit,
            offset=offset,
            framework=framework,
            status=status,
            role=role,
            is_active=is_active,
            search=search,
        )
        return AgentListResponse(items=items, total=total, limit=limit, offset=offset)

    def get_agent(self, identifier: str) -> Agent:
        return self._get_agent_or_404(identifier)

    def update_agent(self, identifier: str, payload: AgentUpdate) -> Agent:
        agent = self._get_agent_or_404(identifier)
        raw_updates = payload.model_dump(exclude_unset=True, exclude={"capabilities"})
        if "framework" in raw_updates and raw_updates["framework"] is not None:
            raw_updates["framework"] = raw_updates["framework"].value
        if "status" in raw_updates and raw_updates["status"] is not None:
            raw_updates["status"] = raw_updates["status"].value

        caps = (
            [cap.model_dump() for cap in payload.capabilities]
            if payload.capabilities is not None
            else None
        )
        return self.repo.update(agent, updates=raw_updates, capabilities=caps)

    def remove_agent(self, identifier: str, *, hard_delete: bool = False) -> AgentDeleteResponse:
        agent = self._get_agent_or_404(identifier)
        agent_id = agent.id
        slug = agent.slug

        if hard_delete:
            if self.gateway.registry.has(slug):
                self.gateway.unregister_agent(slug)
            self.repo.delete(agent)
            return AgentDeleteResponse(
                id=agent_id,
                slug=slug,
                is_active=False,
                deleted=True,
                message=f"Agent '{slug}' permanently deleted.",
            )

        deactivated = self.repo.deactivate(agent)
        return AgentDeleteResponse(
            id=deactivated.id,
            slug=deactivated.slug,
            is_active=deactivated.is_active,
            deleted=False,
            message=f"Agent '{slug}' deactivated.",
        )

    async def start_agent(self, identifier: str, payload: AgentStartRequest) -> AgentExecutionResponse:
        agent = self._get_agent_or_404(identifier)
        if not agent.is_active:
            raise ConflictError(
                f"Agent '{agent.slug}' is deactivated and cannot execute tasks.",
                details={"agent_id": str(agent.id), "slug": agent.slug},
            )

        if payload.workflow_id is not None and not self.repo.workflow_exists(payload.workflow_id):
            raise NotFoundError(
                f"Workflow '{payload.workflow_id}' was not found.",
                details={"workflow_id": str(payload.workflow_id)},
            )
        if payload.task_id is not None and not self.repo.task_exists(payload.task_id):
            raise NotFoundError(
                f"Task '{payload.task_id}' was not found.",
                details={"task_id": str(payload.task_id)},
            )

        adapter_key = self._resolve_adapter_key(agent)
        if adapter_key is None:
            raise ServiceUnavailableError(
                f"No runtime adapter is attached for agent '{agent.slug}' ({agent.framework}).",
                details={"agent_id": str(agent.id), "framework": agent.framework},
            )

        now = datetime.now(timezone.utc)
        self.repo.update(agent, updates={"status": "running", "last_heartbeat_at": now})
        if self.ws_manager is not None:
            await self.ws_manager.broadcast(
                "dashboard",
                "agent.status_changed",
                {"agent_id": str(agent.id), "slug": agent.slug, "status": "running"},
            )

        correlation_id = f"exec-{uuid.uuid4().hex[:12]}"
        task_ref = str(payload.task_id) if payload.task_id else correlation_id
        workflow_ref = str(payload.workflow_id) if payload.workflow_id else None

        state = await self.gateway.start_agent(
            adapter_key,
            AgentTaskRequest(
                task_id=task_ref,
                workflow_id=workflow_ref,
                title=payload.title,
                input_payload=payload.input_payload,
                simulate_failure=payload.simulate_failure,
                failure_reason=payload.failure_reason,
            ),
        )

        self.repo.update(
            agent,
            updates={
                "status": state.status.value,
                "last_heartbeat_at": datetime.now(timezone.utc),
            },
        )

        duration_ms = (
            int(round(state.execution_time * 1000))
            if state.execution_time is not None
            else None
        )
        cost_attr = self.cost_calculator.resolve_execution_cost(
            provider=agent.framework,
            state=state,
        )
        execution = self.repo.record_execution(
            agent=agent,
            workflow_id=payload.workflow_id,
            task_id=payload.task_id,
            correlation_id=correlation_id,
            status=state.status.value,
            input_summary={"title": payload.title, "keys": sorted(payload.input_payload.keys())},
            output_summary=state.output,
            error_message=state.error_message,
            duration_ms=duration_ms,
            started_at=state.started_at or now,
            finished_at=state.completed_at,
            logs=[entry.model_dump() for entry in state.logs],
            events=[ev.model_dump() for ev in state.events],
            model_name=state.token_usage.model_name,
            provider=agent.framework,
            prompt_tokens=state.token_usage.prompt_tokens,
            completion_tokens=state.token_usage.completion_tokens,
            total_tokens=state.token_usage.total_tokens,
            cost_usd=cost_attr.cost_usd,
            cost_type=cost_attr.cost_type,
            pricing_source=cost_attr.pricing_source,
            pricing_config=cost_attr.pricing_config,
        )

        if self.ws_manager is not None:
            await self.ws_manager.broadcast(
                "dashboard",
                "agent.status_changed",
                {
                    "agent_id": str(agent.id),
                    "slug": agent.slug,
                    "status": state.status.value,
                    "progress": state.progress,
                    "execution_id": str(execution.id),
                },
            )
            for entry in state.logs:
                await self.ws_manager.broadcast_many(
                    ["logs", "dashboard"],
                    "log.appended",
                    {
                        "agent_id": str(agent.id),
                        "source": entry.source,
                        "level": entry.level,
                        "message": entry.message,
                        "timestamp": entry.timestamp.isoformat(),
                    },
                )
            if state.status == AgentRuntimeStatus.FAILED:
                await self.ws_manager.broadcast(
                    "dashboard",
                    "failure.alert",
                    {
                        "agent_id": str(agent.id),
                        "slug": agent.slug,
                        "error_message": state.error_message,
                        "severity": "high",
                    },
                )

        return AgentExecutionResponse(
            execution_id=execution.id,
            agent_uuid=agent.id,
            agent_id=state.agent_id,
            agent_name=state.agent_name,
            framework=state.framework,
            status=state.status,
            task_id=state.task_id,
            workflow_id=state.workflow_id,
            progress=state.progress,
            started_at=state.started_at,
            completed_at=state.completed_at,
            execution_time=state.execution_time,
            token_usage=state.token_usage,
            estimated_cost=state.estimated_cost,
            error_message=state.error_message,
            output=state.output,
            logs=state.logs,
            events=state.events,
        )

    async def stop_agent(
        self,
        identifier: str,
        payload: AgentStopRequest | None = None,
    ) -> AgentExecutionResponse:
        agent = self._get_agent_or_404(identifier)
        req = payload or AgentStopRequest()
        adapter_key = self._resolve_adapter_key(agent)

        if adapter_key is not None:
            state = await self.gateway.stop_agent(
                adapter_key,
                task_id=req.task_id,
                reason=req.reason,
            )
        else:
            state = AgentExecutionState(
                agent_id=str(agent.id),
                agent_name=agent.name,
                framework=AgentFramework(agent.framework),
                status=AgentRuntimeStatus.STOPPED,
                task_id=req.task_id,
                completed_at=datetime.now(timezone.utc),
            )

        self.repo.update(
            agent,
            updates={
                "status": state.status.value,
                "last_heartbeat_at": datetime.now(timezone.utc),
            },
        )

        return AgentExecutionResponse(
            execution_id=None,
            agent_uuid=agent.id,
            agent_id=state.agent_id,
            agent_name=state.agent_name,
            framework=state.framework,
            status=state.status,
            task_id=state.task_id,
            workflow_id=state.workflow_id,
            progress=state.progress,
            started_at=state.started_at,
            completed_at=state.completed_at,
            execution_time=state.execution_time,
            token_usage=state.token_usage,
            estimated_cost=state.estimated_cost,
            error_message=state.error_message,
            output=state.output,
            logs=state.logs,
            events=state.events,
        )

    async def get_agent_status(self, identifier: str) -> AgentStatusResponse:
        agent = self._get_agent_or_404(identifier)
        adapter_key = self._resolve_adapter_key(agent)
        if adapter_key is not None:
            state = await self.gateway.get_agent_status(adapter_key)
            return AgentStatusResponse(
                agent_uuid=agent.id,
                slug=agent.slug,
                agent_id=state.agent_id,
                agent_name=agent.name,
                framework=agent.framework,
                is_active=agent.is_active,
                status=state.status.value if agent.is_active else agent.status,
                task_id=state.task_id,
                workflow_id=state.workflow_id,
                progress=state.progress,
                started_at=state.started_at,
                completed_at=state.completed_at,
                execution_time=state.execution_time,
                token_usage=state.token_usage,
                estimated_cost=state.estimated_cost,
                error_message=state.error_message,
                last_heartbeat_at=agent.last_heartbeat_at,
                runtime_attached=True,
            )

        return AgentStatusResponse(
            agent_uuid=agent.id,
            slug=agent.slug,
            agent_id=str(agent.id),
            agent_name=agent.name,
            framework=agent.framework,
            is_active=agent.is_active,
            status=agent.status,
            token_usage=TokenUsage(),
            estimated_cost=Decimal("0.000000"),
            last_heartbeat_at=agent.last_heartbeat_at,
            runtime_attached=False,
        )

    async def get_agent_health(self, identifier: str) -> AgentHealthResponse:
        agent = self._get_agent_or_404(identifier)
        adapter_key = self._resolve_adapter_key(agent)
        if adapter_key is not None:
            health = await self.gateway.check_agent_health(adapter_key)
            is_healthy = bool(agent.is_active and health.healthy)
            details = dict(health.details)
            if not agent.is_active:
                details["reason"] = "Agent is deactivated"
            return AgentHealthResponse(
                agent_uuid=agent.id,
                slug=agent.slug,
                agent_id=health.agent_id,
                agent_name=agent.name,
                framework=agent.framework,
                is_active=agent.is_active,
                healthy=is_healthy,
                status=agent.status,
                checked_at=health.checked_at,
                runtime_attached=True,
                details=details,
            )

        return AgentHealthResponse(
            agent_uuid=agent.id,
            slug=agent.slug,
            agent_id=str(agent.id),
            agent_name=agent.name,
            framework=agent.framework,
            is_active=agent.is_active,
            healthy=False,
            status=agent.status,
            checked_at=datetime.now(timezone.utc),
            runtime_attached=False,
            details={"reason": "No runtime adapter attached"},
        )

    def list_agent_executions(
        self,
        identifier: str,
        *,
        limit: int = 20,
        offset: int = 0,
        status: str | None = None,
        workflow_id: uuid.UUID | None = None,
    ) -> AgentExecutionHistoryListResponse:
        agent = self._get_agent_or_404(identifier)
        items, total = self.repo.list_executions(
            agent_id=agent.id,
            limit=limit,
            offset=offset,
            status=status,
            workflow_id=workflow_id,
        )
        return AgentExecutionHistoryListResponse(
            agent_id=agent.id,
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )
