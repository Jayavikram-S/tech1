"""Standardized communication contract shared across mock and real framework agents."""

from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class AgentFramework(str, Enum):
    """Supported agent implementation frameworks."""

    MOCK = "mock"
    LANGCHAIN = "langchain"
    AUTOGEN = "autogen"
    CREWAI = "crewai"
    CUSTOM = "custom"


class AgentRuntimeStatus(str, Enum):
    """Standard runtime states reported by any integrated agent."""

    IDLE = "idle"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"
    PAUSED = "paused"


class TokenUsage(BaseModel):
    """Token accounting reported per task execution."""

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    model_name: str = Field(default="simulated-nexus-v1")


class AgentLogEntry(BaseModel):
    """Structured log entry emitted by an agent during execution."""

    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    level: str = Field(default="INFO")
    source: str
    message: str
    context: dict[str, Any] = Field(default_factory=dict)


class AgentEventMessage(BaseModel):
    """Standard lifecycle event emitted by an agent for monitoring and streaming."""

    event_type: str
    severity: str = Field(default="info")
    agent_id: str
    task_id: str | None = None
    workflow_id: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    payload: dict[str, Any] = Field(default_factory=dict)


class AgentRegistrationPayload(BaseModel):
    """Metadata advertised by an agent adapter upon registration."""

    agent_id: str
    slug: str
    agent_name: str
    framework: AgentFramework
    role: str
    description: str
    version: str = "1.0.0"
    capabilities: list[str] = Field(default_factory=list)
    registered_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AgentTaskRequest(BaseModel):
    """Standardized task execution request passed into any agent adapter."""

    task_id: str
    workflow_id: str | None = None
    title: str = "Execute agent task"
    input_payload: dict[str, Any] = Field(default_factory=dict)
    simulate_failure: bool = False
    failure_reason: str | None = None


class AgentExecutionState(BaseModel):
    """Standardized agent state and execution result contract."""

    agent_id: str
    agent_name: str
    framework: AgentFramework
    status: AgentRuntimeStatus = AgentRuntimeStatus.IDLE
    task_id: str | None = None
    workflow_id: str | None = None
    progress: int = Field(default=0, ge=0, le=100)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    execution_time: float | None = Field(default=None, ge=0.0)
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    estimated_cost: Decimal = Field(default=Decimal("0.000000"), ge=Decimal("0"))
    cost_type: str = Field(default="simulated")
    pricing_source: str = Field(default="simulated_baseline_v1")
    pricing_config: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    output: dict[str, Any] | None = None
    logs: list[AgentLogEntry] = Field(default_factory=list)
    events: list[AgentEventMessage] = Field(default_factory=list)


class AgentHealthStatus(BaseModel):
    """Standard health-check response returned by an agent adapter."""

    agent_id: str
    agent_name: str
    framework: AgentFramework
    healthy: bool
    status: AgentRuntimeStatus
    checked_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    details: dict[str, Any] = Field(default_factory=dict)
