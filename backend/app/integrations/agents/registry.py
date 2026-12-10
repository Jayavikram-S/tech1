"""Registry managing registered agent adapters independently of core orchestration."""

from app.core.exceptions import ConflictError, NotFoundError
from app.integrations.agents.base import BaseAgentAdapter
from app.integrations.agents.contract import (
    AgentFramework,
    AgentHealthStatus,
    AgentRegistrationPayload,
)


class AgentAdapterRegistry:
    """In-memory adapter registry indexed by agent_id and slug."""

    def __init__(self) -> None:
        self._adapters: dict[str, BaseAgentAdapter] = {}
        self._slug_index: dict[str, str] = {}

    def register(self, adapter: BaseAgentAdapter, *, replace: bool = False) -> AgentRegistrationPayload:
        """Register an agent adapter and return its registration payload."""
        reg = adapter.get_registration()
        if not replace and reg.agent_id in self._adapters:
            raise ConflictError(f"Agent '{reg.agent_id}' is already registered.")
        if not replace and reg.slug in self._slug_index:
            raise ConflictError(f"Agent slug '{reg.slug}' is already registered.")

        self._adapters[reg.agent_id] = adapter
        self._slug_index[reg.slug] = reg.agent_id
        return reg

    def unregister(self, identifier: str) -> None:
        """Remove a registered agent adapter by agent_id or slug."""
        adapter = self.get(identifier)
        reg = adapter.get_registration()
        self._adapters.pop(reg.agent_id, None)
        self._slug_index.pop(reg.slug, None)

    def get(self, identifier: str) -> BaseAgentAdapter:
        """Retrieve a registered adapter by agent_id or slug."""
        agent_id = self._slug_index.get(identifier, identifier)
        adapter = self._adapters.get(agent_id)
        if adapter is None:
            raise NotFoundError(
                f"Agent '{identifier}' is not registered in the integration registry.",
                details={"identifier": identifier},
            )
        return adapter

    def has(self, identifier: str) -> bool:
        """Return True if an adapter is registered under the given agent_id or slug."""
        agent_id = self._slug_index.get(identifier, identifier)
        return agent_id in self._adapters

    def list_adapters(self) -> list[BaseAgentAdapter]:
        """Return all registered agent adapters."""
        return list(self._adapters.values())

    def list_registrations(self) -> list[AgentRegistrationPayload]:
        """Return registration metadata for all registered agents."""
        return [adapter.get_registration() for adapter in self._adapters.values()]

    def list_by_framework(self, framework: AgentFramework) -> list[BaseAgentAdapter]:
        """Filter registered adapters by framework."""
        return [
            adapter
            for adapter in self._adapters.values()
            if adapter.get_registration().framework == framework
        ]

    async def health_check_all(self) -> list[AgentHealthStatus]:
        """Run health checks across all registered agents."""
        return [await adapter.health_check() for adapter in self._adapters.values()]
