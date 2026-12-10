"""Decoupled integration gateway mediating between core backend and agent adapters."""

from app.core.logging import get_logger
from app.integrations.agents import (
    AgentAdapterRegistry,
    AgentExecutionState,
    AgentFramework,
    AgentHealthStatus,
    AgentRegistrationPayload,
    AgentTaskRequest,
    BaseAgentAdapter,
)

logger = get_logger("nexus.agent_gateway")


class AgentIntegrationGateway:
    """Framework-agnostic facade for agent registration, lifecycle, status, and health checks.

    Depends strictly on ``AgentAdapterRegistry`` and ``BaseAgentAdapter`` so mock
    agents can be replaced by LangChain, AutoGen, CrewAI, or custom agents without
    modifying core backend services or orchestration logic.
    """

    def __init__(self, registry: AgentAdapterRegistry | None = None) -> None:
        self._registry = registry or AgentAdapterRegistry()

    @property
    def registry(self) -> AgentAdapterRegistry:
        """Return the underlying adapter registry."""
        return self._registry

    def register_agent(
        self,
        adapter: BaseAgentAdapter,
        *,
        replace: bool = False,
    ) -> AgentRegistrationPayload:
        """Register an agent adapter through the standardized contract."""
        reg = self._registry.register(adapter, replace=replace)
        logger.info(
            "Registered agent id=%s slug=%s framework=%s",
            reg.agent_id,
            reg.slug,
            reg.framework.value,
        )
        return reg

    def unregister_agent(self, identifier: str) -> None:
        """Unregister an agent adapter by agent_id or slug."""
        self._registry.unregister(identifier)
        logger.info("Unregistered agent identifier=%s", identifier)

    def list_agents(
        self,
        *,
        framework: AgentFramework | None = None,
    ) -> list[AgentRegistrationPayload]:
        """List registered agents, optionally filtered by framework."""
        if framework is not None:
            return [
                adapter.get_registration()
                for adapter in self._registry.list_by_framework(framework)
            ]
        return self._registry.list_registrations()

    def get_agent_registration(self, identifier: str) -> AgentRegistrationPayload:
        """Fetch registration metadata for a registered agent."""
        return self._registry.get(identifier).get_registration()

    async def start_agent(
        self,
        identifier: str,
        request: AgentTaskRequest,
    ) -> AgentExecutionState:
        """Dispatch a standardized task request to the target agent adapter."""
        adapter = self._registry.get(identifier)
        logger.info(
            "Starting agent identifier=%s task_id=%s workflow_id=%s",
            identifier,
            request.task_id,
            request.workflow_id,
        )
        state = await adapter.start(request)
        logger.info(
            "Agent finished identifier=%s status=%s progress=%s%% duration=%ss",
            identifier,
            state.status.value,
            state.progress,
            state.execution_time,
        )
        return state

    async def stop_agent(
        self,
        identifier: str,
        *,
        task_id: str | None = None,
        reason: str | None = None,
    ) -> AgentExecutionState:
        """Request cooperative stop of the target agent."""
        adapter = self._registry.get(identifier)
        logger.warning("Stopping agent identifier=%s reason=%s", identifier, reason)
        return await adapter.stop(task_id=task_id, reason=reason)

    async def get_agent_status(self, identifier: str) -> AgentExecutionState:
        """Return current execution state for the target agent."""
        adapter = self._registry.get(identifier)
        return await adapter.get_status()

    async def check_agent_health(self, identifier: str) -> AgentHealthStatus:
        """Run a health check against a single registered agent."""
        adapter = self._registry.get(identifier)
        return await adapter.health_check()

    async def check_all_health(self) -> list[AgentHealthStatus]:
        """Run health checks across all registered agents."""
        return await self._registry.health_check_all()
