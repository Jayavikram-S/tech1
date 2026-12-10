"""Multi-Agent Workflow Orchestration REST API endpoints."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Body, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.v1.failures import get_failure_service
from app.core.database import get_db
from app.monitoring import CostCalculatorService, FailureDetectionService
from app.repositories.agent_repository import AgentRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.common import ErrorResponse
from app.schemas.failure import WorkflowDependencyGraphResponse
from app.schemas.workflow import (
    TaskListResponse,
    WorkflowCreate,
    WorkflowDependenciesUpdate,
    WorkflowDetailRead,
    WorkflowExecutionHistoryListResponse,
    WorkflowListResponse,
    WorkflowRunRequest,
    WorkflowRunResponse,
    WorkflowStageAssignRequest,
    WorkflowStageRunRequest,
)
from app.services.agent_gateway import AgentIntegrationGateway
from app.services.agent_service import AdapterFactory
from app.services.workflow_service import WorkflowControlRegistry, WorkflowService
from app.websocket.manager import WebSocketConnectionManager

router = APIRouter(prefix="/workflows", tags=["Workflows"])

WORKFLOW_ERROR_RESPONSES = {
    404: {"model": ErrorResponse, "description": "Workflow, stage, or agent not found"},
    409: {"model": ErrorResponse, "description": "Workflow state or dependency conflict"},
    422: {"model": ErrorResponse, "description": "Validation or cyclic DAG error"},
    503: {"model": ErrorResponse, "description": "Stage agent runtime adapter unavailable"},
}


def get_workflow_service(
    request: Request,
    db: Session = Depends(get_db),
) -> WorkflowService:
    """Resolve WorkflowService wired with DB repositories, gateway, and control registry."""
    settings = getattr(request.app.state, "settings", None)
    gateway: AgentIntegrationGateway = request.app.state.agent_gateway
    adapter_factory: AdapterFactory | None = getattr(request.app.state, "mock_adapter_factory", None)
    controls: WorkflowControlRegistry = request.app.state.workflow_controls
    ws_manager: WebSocketConnectionManager | None = getattr(request.app.state, "ws_manager", None)
    pricing_cfg = settings.PROVIDER_PRICING_CONFIG if settings is not None else {}
    return WorkflowService(
        workflow_repo=WorkflowRepository(db),
        agent_repo=AgentRepository(db),
        gateway=gateway,
        adapter_factory=adapter_factory,
        control_registry=controls,
        ws_manager=ws_manager,
        cost_calculator=CostCalculatorService(pricing_cfg),
    )


@router.post(
    "",
    response_model=WorkflowDetailRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a 10-Stage SDLC Workflow",
    description=(
        "Create a multi-agent workflow with all 10 SDLC stages, configurable NetworkX-validated "
        "dependencies (supporting parallel branches), and agent assignments."
    ),
    responses={
        404: WORKFLOW_ERROR_RESPONSES[404],
        422: WORKFLOW_ERROR_RESPONSES[422],
    },
)
async def create_workflow(
    payload: WorkflowCreate,
    service: WorkflowService = Depends(get_workflow_service),
) -> WorkflowDetailRead:
    """Create a 10-stage workflow and validate its DAG."""
    return service.create_workflow(payload)


@router.get(
    "",
    response_model=WorkflowListResponse,
    summary="List Workflows",
    description="Retrieve paginated workflows filtered by project key, status, or search term.",
    responses={422: WORKFLOW_ERROR_RESPONSES[422]},
)
async def list_workflows(
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    project_key: Annotated[str | None, Query(description="Filter by project key (e.g. fintech)")] = None,
    status_filter: Annotated[str | None, Query(alias="status", description="Filter by workflow status")] = None,
    q: Annotated[str | None, Query(description="Search by workflow or project name")] = None,
    service: WorkflowService = Depends(get_workflow_service),
) -> WorkflowListResponse:
    """List workflows with pagination and filtering."""
    return service.list_workflows(
        limit=limit,
        offset=offset,
        project_key=project_key,
        status=status_filter,
        search=q,
    )


@router.get(
    "/{workflow_id}",
    response_model=WorkflowDetailRead,
    summary="Retrieve Workflow Details",
    description="Fetch workflow metadata, 10 ordered stages, dependency edges, parallel execution layers, and blocked stages.",
    responses={404: WORKFLOW_ERROR_RESPONSES[404]},
)
async def get_workflow(
    workflow_id: uuid.UUID,
    service: WorkflowService = Depends(get_workflow_service),
) -> WorkflowDetailRead:
    """Retrieve workflow detail view."""
    return service.get_workflow_detail(workflow_id)


@router.patch(
    "/{workflow_id}/stages/{stage_key}/agent",
    response_model=WorkflowDetailRead,
    summary="Assign Agent to Workflow Stage",
    description="Assign or reassign a registered agent (by UUID or slug) to a workflow stage.",
    responses={404: WORKFLOW_ERROR_RESPONSES[404]},
)
async def assign_stage_agent(
    workflow_id: uuid.UUID,
    stage_key: str,
    payload: WorkflowStageAssignRequest,
    service: WorkflowService = Depends(get_workflow_service),
) -> WorkflowDetailRead:
    """Assign an agent to a workflow stage."""
    return service.assign_stage_agent(workflow_id, stage_key, payload.agent_identifier)


@router.put(
    "/{workflow_id}/dependencies",
    response_model=WorkflowDetailRead,
    summary="Configure Workflow Stage Dependencies",
    description="Replace stage dependencies after validating acyclicity with NetworkX.",
    responses={
        404: WORKFLOW_ERROR_RESPONSES[404],
        422: WORKFLOW_ERROR_RESPONSES[422],
    },
)
async def update_workflow_dependencies(
    workflow_id: uuid.UUID,
    payload: WorkflowDependenciesUpdate,
    service: WorkflowService = Depends(get_workflow_service),
) -> WorkflowDetailRead:
    """Update stage dependency DAG for a workflow."""
    return service.update_dependencies(workflow_id, payload)


@router.post(
    "/{workflow_id}/start",
    response_model=WorkflowRunResponse,
    summary="Start Workflow Execution",
    description=(
        "Execute the workflow DAG using the parallel task scheduler, enforcing stage prerequisites, "
        "propagating blocked states on failure, and persisting tasks and execution history."
    ),
    responses=WORKFLOW_ERROR_RESPONSES,
)
async def start_workflow(
    workflow_id: uuid.UUID,
    payload: WorkflowRunRequest = Body(default_factory=WorkflowRunRequest),
    service: WorkflowService = Depends(get_workflow_service),
) -> WorkflowRunResponse:
    """Start executing a workflow DAG."""
    return await service.start_or_resume_workflow(workflow_id, payload, is_resume=False)


@router.post(
    "/{workflow_id}/pause",
    response_model=WorkflowDetailRead,
    summary="Pause Workflow",
    description="Pause an active or pending workflow.",
    responses={
        404: WORKFLOW_ERROR_RESPONSES[404],
        409: WORKFLOW_ERROR_RESPONSES[409],
    },
)
async def pause_workflow(
    workflow_id: uuid.UUID,
    service: WorkflowService = Depends(get_workflow_service),
) -> WorkflowDetailRead:
    """Pause a workflow."""
    return service.pause_workflow(workflow_id)


@router.post(
    "/{workflow_id}/resume",
    response_model=WorkflowRunResponse,
    summary="Resume Workflow",
    description="Resume a paused or failed workflow from incomplete stages.",
    responses=WORKFLOW_ERROR_RESPONSES,
)
async def resume_workflow(
    workflow_id: uuid.UUID,
    payload: WorkflowRunRequest = Body(default_factory=WorkflowRunRequest),
    service: WorkflowService = Depends(get_workflow_service),
) -> WorkflowRunResponse:
    """Resume a paused or failed workflow."""
    return await service.start_or_resume_workflow(workflow_id, payload, is_resume=True)


@router.post(
    "/{workflow_id}/cancel",
    response_model=WorkflowDetailRead,
    summary="Cancel Workflow",
    description="Cancel an active, paused, or pending workflow and mark incomplete stages as cancelled.",
    responses={
        404: WORKFLOW_ERROR_RESPONSES[404],
        409: WORKFLOW_ERROR_RESPONSES[409],
    },
)
async def cancel_workflow(
    workflow_id: uuid.UUID,
    service: WorkflowService = Depends(get_workflow_service),
) -> WorkflowDetailRead:
    """Cancel a workflow."""
    return service.cancel_workflow(workflow_id)


@router.post(
    "/{workflow_id}/stages/{stage_key}/run",
    response_model=WorkflowRunResponse,
    summary="Run Single Workflow Stage",
    description="Execute a single stage only if all prerequisite stages in the dependency DAG are completed.",
    responses=WORKFLOW_ERROR_RESPONSES,
)
async def run_workflow_stage(
    workflow_id: uuid.UUID,
    stage_key: str,
    payload: WorkflowStageRunRequest = Body(default_factory=WorkflowStageRunRequest),
    service: WorkflowService = Depends(get_workflow_service),
) -> WorkflowRunResponse:
    """Run an individual workflow stage after prerequisite verification."""
    return await service.run_single_stage(workflow_id, stage_key, payload)


@router.get(
    "/{workflow_id}/tasks",
    response_model=TaskListResponse,
    summary="List Workflow Tasks",
    description="Retrieve paginated tasks created during workflow stage execution.",
    responses={404: WORKFLOW_ERROR_RESPONSES[404]},
)
async def list_workflow_tasks(
    workflow_id: uuid.UUID,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    service: WorkflowService = Depends(get_workflow_service),
) -> TaskListResponse:
    """List tasks for a workflow."""
    return service.list_tasks(
        workflow_id,
        limit=limit,
        offset=offset,
        status=status_filter,
    )


@router.get(
    "/{workflow_id}/executions",
    response_model=WorkflowExecutionHistoryListResponse,
    summary="Retrieve Workflow Execution History",
    description="Return paginated agent execution history records associated with a workflow.",
    responses={404: WORKFLOW_ERROR_RESPONSES[404]},
)
async def list_workflow_executions(
    workflow_id: uuid.UUID,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    service: WorkflowService = Depends(get_workflow_service),
) -> WorkflowExecutionHistoryListResponse:
    """List execution history for a workflow."""
    return service.list_executions(
        workflow_id,
        limit=limit,
        offset=offset,
        status=status_filter,
    )


@router.get(
    "/{workflow_id}/dependency-graph",
    response_model=WorkflowDependencyGraphResponse,
    summary="Retrieve Workflow Dependency Graph",
    description="Return the NetworkX DAG representation for a workflow including nodes, edges, execution layers, blocked stages, and critical path.",
    responses={404: WORKFLOW_ERROR_RESPONSES[404]},
)
async def get_workflow_dependency_graph(
    workflow_id: uuid.UUID,
    failure_service: FailureDetectionService = Depends(get_failure_service),
) -> WorkflowDependencyGraphResponse:
    """Return workflow dependency DAG summary."""
    return failure_service.get_workflow_dependency_graph(workflow_id)
