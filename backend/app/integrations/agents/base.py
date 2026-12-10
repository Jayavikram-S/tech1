"""Abstract adapter interface decoupling NEXUS core from agent frameworks."""

from abc import ABC, abstractmethod

from app.integrations.agents.contract import (
    AgentExecutionState,
    AgentHealthStatus,
    AgentRegistrationPayload,
    AgentTaskRequest,
)


class BaseAgentAdapter(ABC):
    """Reusable contract implemented by mock, LangChain, AutoGen, and CrewAI adapters."""

    @property
    @abstractmethod
    def agent_id(self) -> str:
        """Unique runtime identifier for this agent instance."""

    @abstractmethod
    def get_registration(self) -> AgentRegistrationPayload:
        """Return registration metadata and declared capabilities."""

    @abstractmethod
    async def start(self, request: AgentTaskRequest) -> AgentExecutionState:
        """Execute a task and return standardized state, telemetry, logs, and events."""

    @abstractmethod
    async def stop(self, task_id: str | None = None, reason: str | None = None) -> AgentExecutionState:
        """Request cooperative cancellation/stop of the running task."""

    @abstractmethod
    async def get_status(self) -> AgentExecutionState:
        """Return the latest standardized execution state of this agent."""

    @abstractmethod
    async def health_check(self) -> AgentHealthStatus:
        """Verify whether the agent runtime or external framework endpoint is healthy."""
