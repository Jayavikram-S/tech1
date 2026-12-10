"""Pydantic schemas for Cost Monitoring and Analytics APIs."""

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
import uuid

from pydantic import BaseModel, Field


class CostRecordRead(BaseModel):
    """Detailed cost record including token breakdown, execution duration, and pricing provenance."""

    id: uuid.UUID
    workflow_id: uuid.UUID | None
    agent_id: uuid.UUID | None
    agent_slug: str | None = None
    agent_name: str | None = None
    task_id: uuid.UUID | None
    execution_id: uuid.UUID | None
    model_name: str
    provider: str
    cost_type: str
    pricing_source: str
    pricing_config: dict[str, Any]
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cost_usd: Decimal
    duration_ms: int | None = None
    recorded_at: datetime
    created_at: datetime


class CostListResponse(BaseModel):
    """Paginated cost records response."""

    items: list[CostRecordRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)


class AgentCostSummary(BaseModel):
    """Aggregated cost, token, duration, and cost-per-task metrics for an agent."""

    agent_id: uuid.UUID | None
    agent_slug: str | None = None
    agent_name: str
    provider: str | None = None
    executions_count: int = Field(..., ge=0)
    tasks_count: int = Field(..., ge=0)
    prompt_tokens: int = Field(..., ge=0)
    completion_tokens: int = Field(..., ge=0)
    total_tokens: int = Field(..., ge=0)
    total_cost_usd: Decimal
    simulated_cost_usd: Decimal
    reported_cost_usd: Decimal
    cost_per_task_usd: Decimal
    total_duration_ms: int = Field(..., ge=0)
    avg_duration_ms: float = Field(..., ge=0.0)
    share_percent: float = Field(..., ge=0.0)


class AgentCostListResponse(BaseModel):
    """Agent-wise cost aggregation response."""

    items: list[AgentCostSummary]
    total_cost_usd: Decimal
    total_tokens: int = Field(..., ge=0)


class WorkflowCostSummary(BaseModel):
    """Aggregated cost, token, duration, and cost-per-task metrics for a workflow."""

    workflow_id: uuid.UUID | None
    project_key: str | None = None
    project_name: str | None = None
    workflow_name: str
    executions_count: int = Field(..., ge=0)
    tasks_count: int = Field(..., ge=0)
    prompt_tokens: int = Field(..., ge=0)
    completion_tokens: int = Field(..., ge=0)
    total_tokens: int = Field(..., ge=0)
    total_cost_usd: Decimal
    simulated_cost_usd: Decimal
    reported_cost_usd: Decimal
    cost_per_task_usd: Decimal
    total_duration_ms: int = Field(..., ge=0)
    avg_duration_ms: float = Field(..., ge=0.0)
    share_percent: float = Field(..., ge=0.0)


class WorkflowCostListResponse(BaseModel):
    """Workflow-wise cost aggregation response."""

    items: list[WorkflowCostSummary]
    total_cost_usd: Decimal
    total_tokens: int = Field(..., ge=0)


class CostTrendPoint(BaseModel):
    """Time-bucketed cost and token trend data point."""

    bucket: str
    executions_count: int = Field(..., ge=0)
    prompt_tokens: int = Field(..., ge=0)
    completion_tokens: int = Field(..., ge=0)
    total_tokens: int = Field(..., ge=0)
    total_cost_usd: Decimal
    simulated_cost_usd: Decimal
    reported_cost_usd: Decimal


class CostSummaryResponse(BaseModel):
    """Overall cost summary distinguishing simulated vs reported/configured spend with trends."""

    start_time: datetime | None = None
    end_time: datetime | None = None
    granularity: Literal["hour", "day"] = "day"
    executions_count: int = Field(..., ge=0)
    tasks_count: int = Field(..., ge=0)
    prompt_tokens: int = Field(..., ge=0)
    completion_tokens: int = Field(..., ge=0)
    total_tokens: int = Field(..., ge=0)
    total_cost_usd: Decimal
    simulated_cost_usd: Decimal
    reported_cost_usd: Decimal
    configured_cost_usd: Decimal
    avg_cost_per_task_usd: Decimal
    total_duration_ms: int = Field(..., ge=0)
    avg_duration_ms: float = Field(..., ge=0.0)
    highest_cost_agent: AgentCostSummary | None = None
    trends: list[CostTrendPoint] = Field(default_factory=list)


class AnalyticsOverviewResponse(BaseModel):
    """Unified Control Tower overview combining workflow KPIs, reliability, and cost analytics."""

    total_projects: int = Field(..., ge=0)
    total_workflows: int = Field(..., ge=0)
    active_workflows: int = Field(..., ge=0)
    completed_workflows: int = Field(..., ge=0)
    total_agents: int = Field(..., ge=0)
    active_agents: int = Field(..., ge=0)
    unresolved_failures: int = Field(..., ge=0)
    pending_approvals: int = Field(..., ge=0)
    total_executions: int = Field(..., ge=0)
    successful_executions: int = Field(..., ge=0)
    failed_executions: int = Field(..., ge=0)
    success_rate_percent: float = Field(..., ge=0.0)
    cost_summary: CostSummaryResponse
