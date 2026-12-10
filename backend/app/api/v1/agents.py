"""Agent Management REST API endpoints."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Body, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.monitoring.cost_calculator import CostCalculatorService
from app.repositories.agent_repository import AgentRepository
from app.schemas.agent import (
    AgentCreate,
    AgentDeleteResponse,
    AgentExecutionHistoryListResponse,
    AgentExecutionResponse,
    AgentHealthResponse,
    AgentListResponse,
    AgentRead,
    AgentStartRequest,
    AgentStatusResponse,
    AgentStopRequest,
    AgentUpdate,
)
from app.schemas.common import ErrorResponse
from app.services.agent_gateway import AgentIntegrationGateway
from app.services.agent_service import AdapterFactory, AgentService
from app.websocket.manager import WebSocketConnectionManager

router = APIRouter(prefix="/agents", tags=["Agents"])

COMMON_ERROR_RESPONSES = {
    404: {"model": ErrorResponse, "description": "Agent or referenced resource not found"},
    409: {"model": ErrorResponse, "description": "Conflict with existing agent or state"},
    422: {"model": ErrorResponse, "description": "Input validation error"},
}


def get_agent_service(
    request: Request,
    db: Session = Depends(get_db),
) -> AgentService:
    """Resolve AgentService wired with the active DB session and integration gateway."""
    settings = getattr(request.app.state, "settings", None)
    gateway: AgentIntegrationGateway = request.app.state.agent_gateway
    adapter_factory: AdapterFactory | None = getattr(request.app.state, "mock_adapter_factory", None)
    ws_manager: WebSocketConnectionManager | None = getattr(request.app.state, "ws_manager", None)
    pricing_cfg = settings.PROVIDER_PRICING_CONFIG if settings is not None else {}
    return AgentService(
        repository=AgentRepository(db),
        gateway=gateway,
        adapter_factory=adapter_factory,
        ws_manager=ws_manager,
        cost_calculator=CostCalculatorService(pricing_cfg),
    )


@router.post(
    "",
    response_model=AgentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register an AI Agent",
    description="Persist a new AI agent and its capabilities in PostgreSQL and bind a runtime adapter when applicable.",
    responses={
        409: COMMON_ERROR_RESPONSES[409],
        422: COMMON_ERROR_RESPONSES[422],
    },
)
async def register_agent(
    payload: AgentCreate,
    service: AgentService = Depends(get_agent_service),
) -> AgentRead:
    """Register a new AI agent."""
    return service.register_agent(payload)


@router.get(
    "",
    response_model=AgentListResponse,
    summary="List Registered Agents",
    description="Retrieve a paginated list of agents with optional filtering by framework, status, role, active state, or search query.",
    responses={422: COMMON_ERROR_RESPONSES[422]},
)
async def list_agents(
    limit: Annotated[int, Query(ge=1, le=100, description="Maximum items to return")] = 20,
    offset: Annotated[int, Query(ge=0, description="Pagination offset")] = 0,
    framework: Annotated[str | None, Query(description="Filter by framework (mock, langchain, autogen, crewai, custom)")] = None,
    status_filter: Annotated[str | None, Query(alias="status", description="Filter by current agent status")] = None,
    role: Annotated[str | None, Query(description="Filter by agent role")] = None,
    is_active: Annotated[bool | None, Query(description="Filter by active flag")] = None,
    q: Annotated[str | None, Query(description="Search by name, slug, role, or description")] = None,
    service: AgentService = Depends(get_agent_service),
) -> AgentListResponse:
    """List agents with pagination and filtering."""
    return service.list_agents(
        limit=limit,
        offset=offset,
        framework=framework,
        status=status_filter,
        role=role,
        is_active=is_active,
        search=q,
    )


@router.get(
    "/{agent_id}",
    response_model=AgentRead,
    summary="Retrieve Agent Details",
    description="Fetch detailed metadata and capabilities for an agent by UUID or slug.",
    responses={404: COMMON_ERROR_RESPONSES[404]},
)
async def get_agent(
    agent_id: str,
    service: AgentService = Depends(get_agent_service),
) -> AgentRead:
    """Retrieve a single agent by UUID or slug."""
    return service.get_agent(agent_id)


@router.patch(
    "/{agent_id}",
    response_model=AgentRead,
    summary="Update Agent Information",
    description="Partially update agent metadata, status, configuration, active state, or capabilities.",
    responses=COMMON_ERROR_RESPONSES,
)
async def update_agent(
    agent_id: str,
    payload: AgentUpdate,
    service: AgentService = Depends(get_agent_service),
) -> AgentRead:
    """Update an existing agent."""
    return service.update_agent(agent_id, payload)


@router.delete(
    "/{agent_id}",
    response_model=AgentDeleteResponse,
    summary="Delete or Deactivate an Agent",
    description="Soft-deactivates an agent by default (`hard_delete=false`), or permanently removes it when `hard_delete=true`.",
    responses={404: COMMON_ERROR_RESPONSES[404]},
)
async def delete_agent(
    agent_id: str,
    hard_delete: Annotated[bool, Query(description="Permanently delete agent instead of soft-deactivating")] = False,
    service: AgentService = Depends(get_agent_service),
) -> AgentDeleteResponse:
    """Deactivate or permanently delete an agent."""
    return service.remove_agent(agent_id, hard_delete=hard_delete)


@router.post(
    "/{agent_id}/start",
    response_model=AgentExecutionResponse,
    summary="Start Agent Execution",
    description="Execute a task on the target agent through the integration layer and persist execution history, logs, events, cost, and failure records.",
    responses={
        404: COMMON_ERROR_RESPONSES[404],
        409: COMMON_ERROR_RESPONSES[409],
        422: COMMON_ERROR_RESPONSES[422],
        503: {"model": ErrorResponse, "description": "Runtime adapter unavailable"},
    },
)
async def start_agent(
    agent_id: str,
    payload: AgentStartRequest = Body(default_factory=AgentStartRequest),
    service: AgentService = Depends(get_agent_service),
) -> AgentExecutionResponse:
    """Start task execution on the specified agent."""
    return await service.start_agent(agent_id, payload)


@router.post(
    "/{agent_id}/stop",
    response_model=AgentExecutionResponse,
    summary="Stop Agent Execution",
    description="Request cooperative cancellation/stop of a running agent.",
    responses={404: COMMON_ERROR_RESPONSES[404]},
)
async def stop_agent(
    agent_id: str,
    payload: AgentStopRequest = Body(default_factory=AgentStopRequest),
    service: AgentService = Depends(get_agent_service),
) -> AgentExecutionResponse:
    """Stop execution on the specified agent."""
    return await service.stop_agent(agent_id, payload)


@router.get(
    "/{agent_id}/status",
    response_model=AgentStatusResponse,
    summary="Retrieve Agent Status",
    description="Return combined persisted metadata and live runtime execution status for an agent.",
    responses={404: COMMON_ERROR_RESPONSES[404]},
)
async def get_agent_status(
    agent_id: str,
    service: AgentService = Depends(get_agent_service),
) -> AgentStatusResponse:
    """Retrieve current runtime and persisted status for an agent."""
    return await service.get_agent_status(agent_id)


@router.get(
    "/{agent_id}/health",
    response_model=AgentHealthResponse,
    summary="Retrieve Agent Health",
    description="Execute a live health check on the agent's runtime adapter.",
    responses={404: COMMON_ERROR_RESPONSES[404]},
)
async def get_agent_health(
    agent_id: str,
    service: AgentService = Depends(get_agent_service),
) -> AgentHealthResponse:
    """Retrieve health status for an agent."""
    return await service.get_agent_health(agent_id)


@router.get(
    "/{agent_id}/executions",
    response_model=AgentExecutionHistoryListResponse,
    summary="Retrieve Agent Execution History",
    description="Return paginated execution attempts for the specified agent, ordered most recent first.",
    responses={404: COMMON_ERROR_RESPONSES[404], 422: COMMON_ERROR_RESPONSES[422]},
)
async def list_agent_executions(
    agent_id: str,
    limit: Annotated[int, Query(ge=1, le=100, description="Maximum items to return")] = 20,
    offset: Annotated[int, Query(ge=0, description="Pagination offset")] = 0,
    status_filter: Annotated[str | None, Query(alias="status", description="Filter by execution status")] = None,
    workflow_id: Annotated[uuid.UUID | None, Query(description="Filter by workflow UUID")] = None,
    service: AgentService = Depends(get_agent_service),
) -> AgentExecutionHistoryListResponse:
    """Retrieve paginated execution history for an agent."""
    return service.list_agent_executions(
        agent_id,
        limit=limit,
        offset=offset,
        status=status_filter,
        workflow_id=workflow_id,
    )
