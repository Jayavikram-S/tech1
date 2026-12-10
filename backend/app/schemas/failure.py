"""Pydantic schemas for Failure Detection, Dependency Analysis, and Graph APIs."""

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field


class FailureRead(BaseModel):
    """Persisted operational failure record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID | None
    agent_id: uuid.UUID | None
    task_id: uuid.UUID | None
    execution_id: uuid.UUID | None
    severity: str
    error_code: str
    error_message: str
    stack_trace: str | None
    root_cause: str | None
    recovery_steps: list[Any]
    impacted_agents: list[Any]
    is_resolved: bool
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class FailureListResponse(BaseModel):
    """Paginated list of failure records."""

    items: list[FailureRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)


class FailureResolveRequest(BaseModel):
    """Optional resolution notes when closing a failure record."""

    resolution_notes: str | None = Field(default=None, max_length=1000)


class ImpactedNodeSummary(BaseModel):
    """Details about a downstream impacted stage or agent."""

    stage_key: str | None = None
    stage_name: str | None = None
    agent_id: uuid.UUID | None = None
    agent_slug: str | None = None
    agent_name: str | None = None
    impact_type: Literal["direct", "indirect"]
    status: str


class BlockedTaskSummary(BaseModel):
    """Task blocked due to an upstream failure."""

    task_id: uuid.UUID
    title: str
    status: str
    assigned_agent_id: uuid.UUID | None = None


class FailureImpactResponse(BaseModel):
    """Deep dependency and impact analysis for a failure record."""

    failure: FailureRead
    failed_agent_name: str | None = None
    failed_stage_key: str | None = None
    direct_impacted_stages: list[str] = Field(default_factory=list)
    indirect_impacted_stages: list[str] = Field(default_factory=list)
    impacted_agents: list[ImpactedNodeSummary] = Field(default_factory=list)
    blocked_tasks: list[BlockedTaskSummary] = Field(default_factory=list)
    safe_to_continue_stages: list[str] = Field(default_factory=list)
    explanation: str
    recovery_steps: list[str] = Field(default_factory=list)


class FailureDetectionSweepRequest(BaseModel):
    """Configurable thresholds for running an operational failure detection sweep."""

    task_timeout_seconds: int | None = Field(default=None, ge=1, le=86400)
    heartbeat_stale_seconds: int | None = Field(default=None, ge=1, le=86400)
    heartbeat_miss_tolerance: int | None = Field(default=None, ge=1, le=20)
    repeated_failure_threshold: int | None = Field(default=None, ge=2, le=50)
    repeated_failure_window_minutes: int | None = Field(default=None, ge=1, le=10080)


class FailureDetectionSweepResponse(BaseModel):
    """Summary of operational failures detected and transient warnings observed."""

    checked_at: datetime
    detected_failures: list[FailureRead] = Field(default_factory=list)
    transient_warnings: list[dict[str, Any]] = Field(default_factory=list)
    timed_out_task_ids: list[uuid.UUID] = Field(default_factory=list)
    blocked_task_ids: list[uuid.UUID] = Field(default_factory=list)
    repeated_failure_agent_ids: list[uuid.UUID] = Field(default_factory=list)


class AgentDependencyRecordRead(BaseModel):
    """Persisted AgentDependency row with resolved agent names."""

    id: uuid.UUID
    workflow_id: uuid.UUID | None
    source_agent_id: uuid.UUID
    source_agent_slug: str | None = None
    source_agent_name: str | None = None
    target_agent_id: uuid.UUID
    target_agent_slug: str | None = None
    target_agent_name: str | None = None
    dependency_type: str
    condition: str | None
    is_active: bool
    created_at: datetime


class AgentDependencyListResponse(BaseModel):
    """Paginated list of persisted agent dependency edges."""

    items: list[AgentDependencyRecordRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)


class DependencyGraphNodeRead(BaseModel):
    """Graph node representing a workflow stage and its assigned agent."""

    stage_key: str
    stage_name: str
    stage_order: int
    status: str
    progress_percent: int
    agent_id: uuid.UUID | None = None
    agent_slug: str | None = None
    agent_name: str | None = None
    upstream_dependencies: list[str] = Field(default_factory=list)
    downstream_dependents: list[str] = Field(default_factory=list)
    is_blocked: bool = False
    on_critical_path: bool = False


class DependencyGraphEdgeRead(BaseModel):
    """Directed edge in a workflow dependency graph."""

    source_stage_key: str
    target_stage_key: str
    dependency_type: str
    condition: str | None = None


class WorkflowDependencyGraphResponse(BaseModel):
    """Complete NetworkX DAG representation for a workflow."""

    workflow_id: uuid.UUID
    project_key: str
    project_name: str
    workflow_status: str
    is_acyclic: bool
    nodes: list[DependencyGraphNodeRead]
    edges: list[DependencyGraphEdgeRead]
    execution_layers: list[list[str]]
    blocked_stages: list[str]
    critical_path: list[str]
