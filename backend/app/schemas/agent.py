"""Pydantic request and response schemas for Agent Management APIs."""

from datetime import datetime
from decimal import Decimal
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.integrations.agents.contract import (
    AgentEventMessage,
    AgentFramework,
    AgentLogEntry,
    AgentRuntimeStatus,
    TokenUsage,
)


class AgentCapabilityPayload(BaseModel):
    """Schema for declaring an agent capability."""

    capability_name: str = Field(..., min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    input_schema: dict[str, Any] | None = None
    output_schema: dict[str, Any] | None = None
    is_enabled: bool = True


class AgentCapabilityRead(AgentCapabilityPayload):
    """Persisted capability representation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    updated_at: datetime


class AgentCreate(BaseModel):
    """Request payload for registering a new AI agent."""

    slug: str = Field(
        ...,
        min_length=2,
        max_length=100,
        pattern=r"^[a-z0-9][a-z0-9-]*[a-z0-9]$",
        examples=["code-review-agent"],
    )
    name: str = Field(..., min_length=2, max_length=150, examples=["Code Review Agent"])
    framework: AgentFramework = Field(default=AgentFramework.MOCK)
    role: str = Field(..., min_length=2, max_length=100, examples=["code_review"])
    description: str | None = Field(default=None, max_length=2000)
    version: str = Field(default="1.0.0", min_length=1, max_length=32)
    endpoint_ref: str | None = Field(default=None, max_length=255)
    config_metadata: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True
    capabilities: list[AgentCapabilityPayload] = Field(default_factory=list)


class AgentUpdate(BaseModel):
    """Request payload for updating an existing agent."""

    name: str | None = Field(default=None, min_length=2, max_length=150)
    framework: AgentFramework | None = None
    role: str | None = Field(default=None, min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    status: AgentRuntimeStatus | None = None
    version: str | None = Field(default=None, min_length=1, max_length=32)
    endpoint_ref: str | None = Field(default=None, max_length=255)
    config_metadata: dict[str, Any] | None = None
    is_active: bool | None = None
    capabilities: list[AgentCapabilityPayload] | None = None


class AgentRead(BaseModel):
    """Detailed agent response returned by agent endpoints."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    name: str
    framework: str
    role: str
    description: str | None
    status: str
    version: str
    endpoint_ref: str | None
    config_metadata: dict[str, Any]
    is_active: bool
    last_heartbeat_at: datetime | None
    created_at: datetime
    updated_at: datetime
    capabilities: list[AgentCapabilityRead] = Field(default_factory=list)


class AgentListResponse(BaseModel):
    """Paginated list of registered agents."""

    items: list[AgentRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)


class AgentDeleteResponse(BaseModel):
    """Response confirming agent deactivation or deletion."""

    id: uuid.UUID
    slug: str
    is_active: bool
    deleted: bool
    message: str


class AgentStartRequest(BaseModel):
    """Request body to start executing an agent task."""

    workflow_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    title: str = Field(default="Execute agent task", min_length=1, max_length=200)
    input_payload: dict[str, Any] = Field(default_factory=dict)
    simulate_failure: bool = False
    failure_reason: str | None = Field(default=None, max_length=500)


class AgentStopRequest(BaseModel):
    """Optional parameters when requesting an agent stop."""

    task_id: str | None = Field(default=None, max_length=100)
    reason: str | None = Field(default=None, max_length=500)


class AgentExecutionResponse(BaseModel):
    """Response returned after starting or stopping an agent execution."""

    execution_id: uuid.UUID | None = None
    agent_uuid: uuid.UUID
    agent_id: str
    agent_name: str
    framework: AgentFramework
    status: AgentRuntimeStatus
    task_id: str | None = None
    workflow_id: str | None = None
    progress: int = Field(default=0, ge=0, le=100)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    execution_time: float | None = Field(default=None, ge=0.0)
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    estimated_cost: Decimal = Field(default=Decimal("0.000000"))
    error_message: str | None = None
    output: dict[str, Any] | None = None
    logs: list[AgentLogEntry] = Field(default_factory=list)
    events: list[AgentEventMessage] = Field(default_factory=list)


class AgentStatusResponse(BaseModel):
    """Combined persisted and runtime status snapshot for an agent."""

    agent_uuid: uuid.UUID
    slug: str
    agent_id: str
    agent_name: str
    framework: str
    is_active: bool
    status: str
    task_id: str | None = None
    workflow_id: str | None = None
    progress: int = Field(default=0, ge=0, le=100)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    execution_time: float | None = None
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    estimated_cost: Decimal = Field(default=Decimal("0.000000"))
    error_message: str | None = None
    last_heartbeat_at: datetime | None = None
    runtime_attached: bool = False


class AgentHealthResponse(BaseModel):
    """Health-check payload for a registered agent."""

    agent_uuid: uuid.UUID
    slug: str
    agent_id: str
    agent_name: str
    framework: str
    is_active: bool
    healthy: bool
    status: str
    checked_at: datetime
    runtime_attached: bool
    details: dict[str, Any] = Field(default_factory=dict)


class AgentExecutionHistoryRead(BaseModel):
    """Persisted execution history item."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    agent_id: uuid.UUID
    workflow_id: uuid.UUID | None
    task_id: uuid.UUID | None
    correlation_id: str
    attempt_number: int
    status: str
    input_summary: dict[str, Any] | None
    output_summary: dict[str, Any] | None
    error_message: str | None
    duration_ms: int | None
    started_at: datetime
    finished_at: datetime | None
    created_at: datetime


class AgentExecutionHistoryListResponse(BaseModel):
    """Paginated execution history response for an agent."""

    agent_id: uuid.UUID
    items: list[AgentExecutionHistoryRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
