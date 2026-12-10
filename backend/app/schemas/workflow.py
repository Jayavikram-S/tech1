"""Pydantic schemas for Multi-Agent Workflow Orchestration APIs."""

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.agent import AgentExecutionHistoryRead


class WorkflowDependencyInput(BaseModel):
    """Directed dependency edge between two workflow stages."""

    source_stage_key: str = Field(..., min_length=2, max_length=100)
    target_stage_key: str = Field(..., min_length=2, max_length=100)
    dependency_type: Literal["hard", "soft", "approval_gate"] = "hard"
    condition: str | None = Field(default=None, max_length=255)


class WorkflowDependenciesUpdate(BaseModel):
    """Replace stage dependency edges for a workflow."""

    dependencies: list[WorkflowDependencyInput]


class WorkflowStageAssignRequest(BaseModel):
    """Assign an agent (by UUID or slug) to a workflow stage."""

    agent_identifier: str = Field(..., min_length=1, max_length=150)


class StageExecutionOverride(BaseModel):
    """Per-stage execution options (e.g. custom input or simulated failure)."""

    input_payload: dict[str, Any] = Field(default_factory=dict)
    simulate_failure: bool = False
    failure_reason: str | None = Field(default=None, max_length=500)


class WorkflowCreate(BaseModel):
    """Request payload to create a 10-stage SDLC workflow."""

    project_key: str = Field(..., min_length=2, max_length=64, examples=["fintech"])
    project_name: str = Field(..., min_length=2, max_length=200, examples=["FinTech Core Migration"])
    name: str = Field(..., min_length=2, max_length=200, examples=["Release v3 Pipeline"])
    description: str | None = Field(default=None, max_length=2000)
    stage_assignments: dict[str, str] = Field(default_factory=dict)
    dependencies: list[WorkflowDependencyInput] | None = None
    auto_provision_agents: bool = True
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class WorkflowRunRequest(BaseModel):
    """Options when starting or resuming a workflow orchestration run."""

    max_concurrency: int = Field(default=4, ge=1, le=10)
    input_payload: dict[str, Any] = Field(default_factory=dict)
    stage_overrides: dict[str, StageExecutionOverride] = Field(default_factory=dict)


class WorkflowStageRunRequest(BaseModel):
    """Options when executing a single workflow stage."""

    title: str | None = Field(default=None, max_length=200)
    input_payload: dict[str, Any] = Field(default_factory=dict)
    simulate_failure: bool = False
    failure_reason: str | None = Field(default=None, max_length=500)


class WorkflowStageRead(BaseModel):
    """Serialized workflow stage status."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID
    agent_id: uuid.UUID | None
    stage_key: str
    name: str
    stage_order: int
    status: str
    progress_percent: int
    status_summary: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class WorkflowDependencyRead(BaseModel):
    """Serialized agent/stage dependency edge."""

    source_stage_key: str
    target_stage_key: str
    source_agent_id: uuid.UUID | None = None
    target_agent_id: uuid.UUID | None = None
    dependency_type: str
    condition: str | None = None


class WorkflowRead(BaseModel):
    """Summary workflow payload."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_key: str
    project_name: str
    name: str
    description: str | None
    status: str
    progress_percent: int
    created_by_id: uuid.UUID | None
    started_at: datetime | None
    completed_at: datetime | None
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class WorkflowDetailRead(WorkflowRead):
    """Detailed workflow payload including 10 stages, DAG edges, and parallel layers."""

    stages: list[WorkflowStageRead] = Field(default_factory=list)
    dependencies: list[WorkflowDependencyRead] = Field(default_factory=list)
    execution_layers: list[list[str]] = Field(default_factory=list)
    blocked_stages: list[str] = Field(default_factory=list)


class WorkflowListResponse(BaseModel):
    """Paginated list of workflows."""

    items: list[WorkflowRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)


class WorkflowRunResponse(BaseModel):
    """Response returned by workflow start/pause/resume/cancel actions."""

    workflow: WorkflowDetailRead
    executed_stages: list[str] = Field(default_factory=list)
    failed_stages: list[str] = Field(default_factory=list)
    blocked_stages: list[str] = Field(default_factory=list)
    parallel_waves: list[list[str]] = Field(default_factory=list)
    halted_reason: str | None = None


class TaskRead(BaseModel):
    """Serialized task record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID
    stage_id: uuid.UUID | None
    assigned_agent_id: uuid.UUID | None
    title: str
    description: str | None
    status: str
    priority: int
    input_payload: dict[str, Any]
    output_payload: dict[str, Any] | None
    retry_count: int
    max_retries: int
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class TaskListResponse(BaseModel):
    """Paginated list of workflow tasks."""

    workflow_id: uuid.UUID
    items: list[TaskRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)


class WorkflowExecutionHistoryListResponse(BaseModel):
    """Paginated execution history across a workflow."""

    workflow_id: uuid.UUID
    items: list[AgentExecutionHistoryRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
