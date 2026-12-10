"""Failure detection and cross-agent dependency analysis REST API endpoints."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Body, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.monitoring import FailureDetectionService, HeartbeatMissTracker
from app.repositories.failure_repository import FailureRepository
from app.repositories.monitoring_repository import MonitoringRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.common import ErrorResponse
from app.schemas.failure import (
    AgentDependencyListResponse,
    FailureDetectionSweepRequest,
    FailureDetectionSweepResponse,
    FailureImpactResponse,
    FailureListResponse,
    FailureRead,
    FailureResolveRequest,
)
from app.websocket.manager import WebSocketConnectionManager

router = APIRouter(tags=["Failures & Dependencies"])


def get_failure_service(
    request: Request,
    db: Session = Depends(get_db),
) -> FailureDetectionService:
    """Resolve FailureDetectionService wired with repositories and thresholds."""
    settings = getattr(request.app.state, "settings", None)
    ws_manager: WebSocketConnectionManager | None = getattr(request.app.state, "ws_manager", None)
    miss_tracker: HeartbeatMissTracker | None = getattr(request.app.state, "heartbeat_miss_tracker", None)
    return FailureDetectionService(
        failure_repo=FailureRepository(db),
        workflow_repo=WorkflowRepository(db),
        monitoring_repo=MonitoringRepository(db),
        ws_manager=ws_manager,
        miss_tracker=miss_tracker,
        task_timeout_seconds=settings.TASK_TIMEOUT_SECONDS if settings else 300,
        heartbeat_stale_seconds=settings.HEARTBEAT_STALE_SECONDS if settings else 60,
        heartbeat_miss_tolerance=settings.HEARTBEAT_MISS_TOLERANCE if settings else 2,
        repeated_failure_threshold=settings.REPEATED_FAILURE_THRESHOLD if settings else 3,
        repeated_failure_window_minutes=settings.REPEATED_FAILURE_WINDOW_MINUTES if settings else 60,
    )


@router.get(
    "/failures",
    response_model=FailureListResponse,
    summary="List Failure Records",
    description="Retrieve paginated operational failure records filtered by workflow, agent, severity, error code, or resolution status.",
    responses={422: {"model": ErrorResponse, "description": "Validation error"}},
)
async def list_failures(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    workflow_id: Annotated[uuid.UUID | None, Query()] = None,
    agent_id: Annotated[uuid.UUID | None, Query()] = None,
    severity: Annotated[str | None, Query(description="low, medium, high, critical")] = None,
    error_code: Annotated[str | None, Query()] = None,
    is_resolved: Annotated[bool | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
    service: FailureDetectionService = Depends(get_failure_service),
) -> FailureListResponse:
    """List persisted failure records."""
    return service.list_failures(
        limit=limit,
        offset=offset,
        workflow_id=workflow_id,
        agent_id=agent_id,
        severity=severity,
        error_code=error_code,
        is_resolved=is_resolved,
        search=q,
    )


@router.post(
    "/failures/detect",
    response_model=FailureDetectionSweepResponse,
    summary="Run Failure Detection Sweep",
    description=(
        "Detect task timeouts, persistent missing heartbeats (ignoring temporary single misses), "
        "dependency/blocked downstream stages and tasks, and repeated agent execution failures."
    ),
)
async def detect_failures(
    payload: FailureDetectionSweepRequest = Body(default_factory=FailureDetectionSweepRequest),
    service: FailureDetectionService = Depends(get_failure_service),
) -> FailureDetectionSweepResponse:
    """Run operational failure detection sweep."""
    return await service.run_detection_sweep(payload)


@router.get(
    "/failures/{failure_id}",
    response_model=FailureRead,
    summary="Retrieve Failure Details",
    responses={404: {"model": ErrorResponse, "description": "Failure record not found"}},
)
async def get_failure(
    failure_id: uuid.UUID,
    service: FailureDetectionService = Depends(get_failure_service),
) -> FailureRead:
    """Get a single failure record."""
    return service.get_failure(failure_id)


@router.get(
    "/failures/{failure_id}/impact",
    response_model=FailureImpactResponse,
    summary="Analyze Failure Dependency & Downstream Impact",
    description="Compute direct/indirect impacted stages and agents, blocked tasks, safe-to-continue stages, and recovery steps.",
    responses={404: {"model": ErrorResponse, "description": "Failure record not found"}},
)
async def get_failure_impact(
    failure_id: uuid.UUID,
    service: FailureDetectionService = Depends(get_failure_service),
) -> FailureImpactResponse:
    """Analyze downstream dependency impact for a failure record."""
    return service.get_failure_impact(failure_id)


@router.post(
    "/failures/{failure_id}/resolve",
    response_model=FailureRead,
    summary="Resolve Failure Record",
    responses={404: {"model": ErrorResponse, "description": "Failure record not found"}},
)
async def resolve_failure(
    failure_id: uuid.UUID,
    payload: FailureResolveRequest = Body(default_factory=FailureResolveRequest),
    service: FailureDetectionService = Depends(get_failure_service),
) -> FailureRead:
    """Mark a failure record as resolved."""
    return service.resolve_failure(failure_id, resolution_notes=payload.resolution_notes)


@router.get(
    "/dependencies",
    response_model=AgentDependencyListResponse,
    summary="List Agent Dependencies",
    description="Retrieve persisted directed dependency edges between agents across workflows.",
)
async def list_dependencies(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    workflow_id: Annotated[uuid.UUID | None, Query()] = None,
    source_agent_id: Annotated[uuid.UUID | None, Query()] = None,
    target_agent_id: Annotated[uuid.UUID | None, Query()] = None,
    dependency_type: Annotated[str | None, Query()] = None,
    is_active: Annotated[bool | None, Query()] = None,
    service: FailureDetectionService = Depends(get_failure_service),
) -> AgentDependencyListResponse:
    """List persisted agent dependency edges."""
    return service.list_dependencies(
        limit=limit,
        offset=offset,
        workflow_id=workflow_id,
        source_agent_id=source_agent_id,
        target_agent_id=target_agent_id,
        dependency_type=dependency_type,
        is_active=is_active,
    )
