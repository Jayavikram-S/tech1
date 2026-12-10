"""Pydantic schemas for centralized logging, agent monitoring, and heartbeats."""

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

LogLevelLiteral = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class LogIngestItem(BaseModel):
    """Normalized log ingestion payload from an agent or subsystem."""

    agent_id: uuid.UUID | None = None
    workflow_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    execution_id: uuid.UUID | None = None
    level: str = Field(default="INFO")
    source: str = Field(default="system", min_length=1, max_length=100)
    message: str = Field(..., min_length=1, max_length=10000)
    context_data: dict[str, Any] = Field(default_factory=dict)
    logged_at: datetime | None = None

    @field_validator("level")
    @classmethod
    def normalize_level(cls, value: str) -> str:
        upper = value.strip().upper()
        alias = {"WARN": "WARNING", "ERR": "ERROR", "FATAL": "CRITICAL"}.get(upper, upper)
        if alias not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("Log level must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL.")
        return alias


class LogBatchIngestRequest(BaseModel):
    """Ingest one or more normalized log entries."""

    logs: list[LogIngestItem] = Field(..., min_length=1, max_length=200)


class LogRead(BaseModel):
    """Persisted centralized log record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID | None
    agent_id: uuid.UUID | None
    task_id: uuid.UUID | None
    execution_id: uuid.UUID | None
    level: str
    source: str
    message: str
    context_data: dict[str, Any]
    logged_at: datetime
    created_at: datetime


class LogListResponse(BaseModel):
    """Paginated centralized logs response."""

    items: list[LogRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)


class AgentEventRead(BaseModel):
    """Persisted lifecycle event record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    agent_id: uuid.UUID | None
    workflow_id: uuid.UUID | None
    event_type: str
    severity: str
    payload: dict[str, Any]
    occurred_at: datetime
    created_at: datetime


class AgentEventListResponse(BaseModel):
    """Paginated lifecycle events response."""

    items: list[AgentEventRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)


class CurrentTaskSnapshot(BaseModel):
    """Summary of an agent's current or most recent task."""

    task_id: uuid.UUID
    workflow_id: uuid.UUID
    title: str
    status: str
    progress_percent: int = Field(default=0, ge=0, le=100)


class AgentMonitoringSnapshot(BaseModel):
    """Comprehensive real-time monitoring metrics for a single agent."""

    agent_id: uuid.UUID
    slug: str
    name: str
    framework: str
    role: str
    is_active: bool
    online_status: Literal["online", "offline", "stale"]
    status: str
    task_progress: int = Field(default=0, ge=0, le=100)
    current_task: CurrentTaskSnapshot | None = None
    execution_duration_ms: int | None = None
    last_heartbeat_at: datetime | None = None
    heartbeat_age_seconds: float | None = None
    is_stale: bool = False
    total_executions: int = Field(default=0, ge=0)
    successful_executions: int = Field(default=0, ge=0)
    failed_executions: int = Field(default=0, ge=0)


class AgentMonitoringListResponse(BaseModel):
    """Aggregated monitoring snapshot across all agents."""

    items: list[AgentMonitoringSnapshot]
    total: int = Field(..., ge=0)
    online_count: int = Field(default=0, ge=0)
    offline_count: int = Field(default=0, ge=0)
    stale_count: int = Field(default=0, ge=0)
    checked_at: datetime


class HeartbeatRequest(BaseModel):
    """Heartbeat ping reported by a running or idle agent."""

    status: str | None = Field(default=None, max_length=32)
    task_progress: int | None = Field(default=None, ge=0, le=100)
    details: dict[str, Any] = Field(default_factory=dict)


class HeartbeatResponse(BaseModel):
    """Response confirming recorded heartbeat."""

    agent_id: uuid.UUID
    slug: str
    online_status: Literal["online", "offline", "stale"]
    status: str
    last_heartbeat_at: datetime


class StaleHeartbeatSweepResponse(BaseModel):
    """Result of scanning for stale or disconnected agents."""

    stale_threshold_seconds: int
    checked_at: datetime
    stale_agents: list[AgentMonitoringSnapshot]
    offline_agents: list[AgentMonitoringSnapshot]
