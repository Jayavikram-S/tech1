"""AI Agent Cost Monitoring and Analytics REST API endpoints."""

from datetime import datetime
from typing import Annotated, Literal
import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.monitoring import CostAnalyticsService
from app.repositories.cost_repository import CostRepository
from app.schemas.common import ErrorResponse
from app.schemas.cost import (
    AgentCostListResponse,
    AnalyticsOverviewResponse,
    CostListResponse,
    CostSummaryResponse,
    WorkflowCostListResponse,
)

router = APIRouter(tags=["Costs & Analytics"])


def get_cost_analytics_service(db: Session = Depends(get_db)) -> CostAnalyticsService:
    """Resolve CostAnalyticsService wired with CostRepository."""
    return CostAnalyticsService(CostRepository(db))


@router.get(
    "/costs",
    response_model=CostListResponse,
    summary="List Cost Records",
    description=(
        "Retrieve paginated token and execution cost records with pricing provenance "
        "(`cost_type`, `pricing_source`, `pricing_config`), duration, and date-range filters."
    ),
    responses={422: {"model": ErrorResponse, "description": "Validation error"}},
)
async def list_costs(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    start_time: Annotated[datetime | None, Query(description="Filter records at or after ISO-8601 timestamp")] = None,
    end_time: Annotated[datetime | None, Query(description="Filter records at or before ISO-8601 timestamp")] = None,
    agent_id: Annotated[uuid.UUID | None, Query()] = None,
    workflow_id: Annotated[uuid.UUID | None, Query()] = None,
    task_id: Annotated[uuid.UUID | None, Query()] = None,
    provider: Annotated[str | None, Query()] = None,
    cost_type: Annotated[Literal["simulated", "reported", "configured", "unconfigured"] | None, Query()] = None,
    service: CostAnalyticsService = Depends(get_cost_analytics_service),
) -> CostListResponse:
    """List detailed cost records."""
    return service.list_costs(
        limit=limit,
        offset=offset,
        start_time=start_time,
        end_time=end_time,
        agent_id=agent_id,
        workflow_id=workflow_id,
        task_id=task_id,
        provider=provider,
        cost_type=cost_type,
    )


@router.get(
    "/costs/agents",
    response_model=AgentCostListResponse,
    summary="Aggregate Costs by Agent",
    description="Aggregate input/output/total tokens, simulated vs reported USD cost, cost per task, duration, and spend share per agent.",
)
async def list_agent_costs(
    start_time: Annotated[datetime | None, Query()] = None,
    end_time: Annotated[datetime | None, Query()] = None,
    workflow_id: Annotated[uuid.UUID | None, Query()] = None,
    cost_type: Annotated[Literal["simulated", "reported", "configured", "unconfigured"] | None, Query()] = None,
    service: CostAnalyticsService = Depends(get_cost_analytics_service),
) -> AgentCostListResponse:
    """Return agent-wise cost aggregation."""
    return service.get_agent_costs(
        start_time=start_time,
        end_time=end_time,
        workflow_id=workflow_id,
        cost_type=cost_type,
    )


@router.get(
    "/costs/workflows",
    response_model=WorkflowCostListResponse,
    summary="Aggregate Costs by Workflow",
    description="Aggregate token usage, simulated vs reported USD cost, cost per task, and execution duration per workflow.",
)
async def list_workflow_costs(
    start_time: Annotated[datetime | None, Query()] = None,
    end_time: Annotated[datetime | None, Query()] = None,
    agent_id: Annotated[uuid.UUID | None, Query()] = None,
    cost_type: Annotated[Literal["simulated", "reported", "configured", "unconfigured"] | None, Query()] = None,
    service: CostAnalyticsService = Depends(get_cost_analytics_service),
) -> WorkflowCostListResponse:
    """Return workflow-wise cost aggregation."""
    return service.get_workflow_costs(
        start_time=start_time,
        end_time=end_time,
        agent_id=agent_id,
        cost_type=cost_type,
    )


@router.get(
    "/costs/summary",
    response_model=CostSummaryResponse,
    summary="Get Cost Summary & Trends",
    description="Return overall token & USD cost summary, simulated vs reported/configured breakdown, highest-cost agent, and time-bucketed trends.",
)
async def get_cost_summary(
    start_time: Annotated[datetime | None, Query()] = None,
    end_time: Annotated[datetime | None, Query()] = None,
    agent_id: Annotated[uuid.UUID | None, Query()] = None,
    workflow_id: Annotated[uuid.UUID | None, Query()] = None,
    cost_type: Annotated[Literal["simulated", "reported", "configured", "unconfigured"] | None, Query()] = None,
    granularity: Annotated[Literal["hour", "day"], Query()] = "day",
    service: CostAnalyticsService = Depends(get_cost_analytics_service),
) -> CostSummaryResponse:
    """Return cost summary and time-series trends."""
    return service.get_cost_summary(
        start_time=start_time,
        end_time=end_time,
        agent_id=agent_id,
        workflow_id=workflow_id,
        cost_type=cost_type,
        granularity=granularity,
    )


@router.get(
    "/analytics/overview",
    response_model=AnalyticsOverviewResponse,
    summary="Get Control Tower Analytics Overview",
    description="Return combined workflow/agent/failure KPIs, execution reliability metrics, and cost analytics.",
)
async def get_analytics_overview(
    project_key: Annotated[str | None, Query(description="Filter workflow KPIs by client project key")] = None,
    start_time: Annotated[datetime | None, Query()] = None,
    end_time: Annotated[datetime | None, Query()] = None,
    granularity: Annotated[Literal["hour", "day"], Query()] = "day",
    service: CostAnalyticsService = Depends(get_cost_analytics_service),
) -> AnalyticsOverviewResponse:
    """Return combined Control Tower analytics overview."""
    return service.get_analytics_overview(
        project_key=project_key,
        start_time=start_time,
        end_time=end_time,
        granularity=granularity,
    )
