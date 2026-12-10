"""Real-time agent monitoring and heartbeat REST endpoints."""

from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.v1.logs import get_monitoring_service
from app.core.database import get_db
from app.monitoring import HeartbeatService, MonitoringService
from app.repositories.agent_repository import AgentRepository
from app.repositories.monitoring_repository import MonitoringRepository
from app.schemas.common import ErrorResponse
from app.schemas.monitoring import (
    AgentMonitoringListResponse,
    AgentMonitoringSnapshot,
    HeartbeatRequest,
    HeartbeatResponse,
    StaleHeartbeatSweepResponse,
)
from app.websocket.manager import WebSocketConnectionManager

router = APIRouter(prefix="/monitoring", tags=["Monitoring & Logs"])


def get_heartbeat_service(
    request: Request,
    db: Session = Depends(get_db),
    monitoring_service: MonitoringService = Depends(get_monitoring_service),
) -> HeartbeatService:
    """Resolve HeartbeatService wired with repositories and WebSocket manager."""
    settings = getattr(request.app.state, "settings", None)
    threshold = settings.HEARTBEAT_STALE_SECONDS if settings is not None else 60
    ws_manager: WebSocketConnectionManager | None = getattr(request.app.state, "ws_manager", None)
    miss_tracker = getattr(request.app.state, "heartbeat_miss_tracker", None)
    return HeartbeatService(
        monitoring_service=monitoring_service,
        monitoring_repo=MonitoringRepository(db),
        agent_repo=AgentRepository(db),
        ws_manager=ws_manager,
        miss_tracker=miss_tracker,
        stale_threshold_seconds=threshold,
    )


@router.get(
    "/agents",
    response_model=AgentMonitoringListResponse,
    summary="Get Real-Time Monitoring Overview for All Agents",
    description=(
        "Returns batched monitoring metrics for every registered agent including online/offline/stale "
        "connectivity, status, task progress, current task, duration, last heartbeat, and execution counts."
    ),
)
async def monitor_all_agents(
    stale_after_seconds: Annotated[int | None, Query(ge=1, le=86400)] = None,
    service: MonitoringService = Depends(get_monitoring_service),
) -> AgentMonitoringListResponse:
    """Return monitoring overview across all agents."""
    return await service.get_all_agent_monitoring(stale_threshold_seconds=stale_after_seconds)


@router.get(
    "/agents/{agent_id}",
    response_model=AgentMonitoringSnapshot,
    summary="Get Real-Time Monitoring Snapshot for One Agent",
    responses={404: {"model": ErrorResponse, "description": "Agent not found"}},
)
async def monitor_single_agent(
    agent_id: str,
    stale_after_seconds: Annotated[int | None, Query(ge=1, le=86400)] = None,
    service: MonitoringService = Depends(get_monitoring_service),
) -> AgentMonitoringSnapshot:
    """Return monitoring metrics for a single agent by UUID or slug."""
    return await service.get_agent_monitoring(
        agent_id,
        stale_threshold_seconds=stale_after_seconds,
    )


@router.post(
    "/agents/{agent_id}/heartbeat",
    response_model=HeartbeatResponse,
    summary="Record Agent Heartbeat",
    description="Update an agent's last heartbeat timestamp, optional status, and broadcast live updates.",
    responses={404: {"model": ErrorResponse, "description": "Agent not found"}},
)
async def record_agent_heartbeat(
    agent_id: str,
    payload: HeartbeatRequest = Body(default_factory=HeartbeatRequest),
    service: HeartbeatService = Depends(get_heartbeat_service),
) -> HeartbeatResponse:
    """Record a heartbeat ping from an agent."""
    return await service.record_heartbeat(agent_id, payload)


@router.post(
    "/heartbeats/sweep",
    response_model=StaleHeartbeatSweepResponse,
    summary="Detect Stale & Disconnected Agents",
    description="Scan all agents for expired heartbeats or disconnected adapters and emit real-time alerts.",
)
async def sweep_stale_heartbeats(
    stale_after_seconds: Annotated[int | None, Query(ge=1, le=86400)] = None,
    service: HeartbeatService = Depends(get_heartbeat_service),
) -> StaleHeartbeatSweepResponse:
    """Run stale and offline heartbeat detection sweep."""
    return await service.sweep_stale_and_offline_agents(
        stale_threshold_seconds=stale_after_seconds
    )
