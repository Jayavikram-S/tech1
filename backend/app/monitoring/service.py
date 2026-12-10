"""Centralized monitoring, log normalization, and heartbeat detection services."""

from datetime import datetime, timezone
from typing import Any
import uuid

from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.models import Agent
from app.repositories.agent_repository import AgentRepository
from app.repositories.monitoring_repository import MonitoringRepository
from app.schemas.monitoring import (
    AgentEventListResponse,
    AgentMonitoringListResponse,
    AgentMonitoringSnapshot,
    CurrentTaskSnapshot,
    HeartbeatRequest,
    HeartbeatResponse,
    LogIngestItem,
    LogListResponse,
    LogRead,
    StaleHeartbeatSweepResponse,
)
from app.services.agent_gateway import AgentIntegrationGateway
from app.websocket.manager import WebSocketConnectionManager

logger = get_logger("nexus.monitoring")


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class MonitoringService:
    """Provides batched agent monitoring views and centralized log/event ingestion."""

    def __init__(
        self,
        monitoring_repo: MonitoringRepository,
        agent_repo: AgentRepository,
        gateway: AgentIntegrationGateway,
        *,
        ws_manager: WebSocketConnectionManager | None = None,
        stale_threshold_seconds: int = 60,
    ) -> None:
        self.repo = monitoring_repo
        self.agent_repo = agent_repo
        self.gateway = gateway
        self.ws_manager = ws_manager
        self.stale_threshold_seconds = stale_threshold_seconds

    async def ingest_logs(self, items: list[LogIngestItem]) -> list[LogRead]:
        """Validate references, normalize levels, persist logs, and stream to WebSockets."""
        agent_ids = {item.agent_id for item in items if item.agent_id is not None}
        workflow_ids = {item.workflow_id for item in items if item.workflow_id is not None}
        task_ids = {item.task_id for item in items if item.task_id is not None}

        missing_agents = agent_ids - self.repo.existing_agent_ids(agent_ids)
        if missing_agents:
            raise NotFoundError(
                f"Referenced agent_id(s) not found: {[str(i) for i in missing_agents]}"
            )
        missing_workflows = workflow_ids - self.repo.existing_workflow_ids(workflow_ids)
        if missing_workflows:
            raise NotFoundError(
                f"Referenced workflow_id(s) not found: {[str(i) for i in missing_workflows]}"
            )
        missing_tasks = task_ids - self.repo.existing_task_ids(task_ids)
        if missing_tasks:
            raise NotFoundError(
                f"Referenced task_id(s) not found: {[str(i) for i in missing_tasks]}"
            )

        rows = self.repo.create_logs_batch([item.model_dump() for item in items])
        serialized = [LogRead.model_validate(row) for row in rows]

        if self.ws_manager is not None:
            for entry in serialized:
                payload = entry.model_dump(mode="json")
                await self.ws_manager.broadcast_many(
                    ["logs", "dashboard"],
                    "log.appended",
                    payload,
                )
        return serialized

    def list_logs(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        agent_id: uuid.UUID | None = None,
        workflow_id: uuid.UUID | None = None,
        task_id: uuid.UUID | None = None,
        level: str | None = None,
        source: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        search: str | None = None,
    ) -> LogListResponse:
        items, total = self.repo.list_logs(
            limit=limit,
            offset=offset,
            agent_id=agent_id,
            workflow_id=workflow_id,
            task_id=task_id,
            level=level,
            source=source,
            start_time=start_time,
            end_time=end_time,
            search=search,
        )
        return LogListResponse(items=items, total=total, limit=limit, offset=offset)

    def list_events(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        agent_id: uuid.UUID | None = None,
        workflow_id: uuid.UUID | None = None,
        event_type: str | None = None,
        severity: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> AgentEventListResponse:
        items, total = self.repo.list_events(
            limit=limit,
            offset=offset,
            agent_id=agent_id,
            workflow_id=workflow_id,
            event_type=event_type,
            severity=severity,
            start_time=start_time,
            end_time=end_time,
        )
        return AgentEventListResponse(items=items, total=total, limit=limit, offset=offset)

    async def _build_snapshots(
        self,
        agents: list[Agent],
        *,
        stale_threshold_seconds: int | None = None,
    ) -> list[AgentMonitoringSnapshot]:
        threshold = stale_threshold_seconds or self.stale_threshold_seconds
        now = datetime.now(timezone.utc)
        agent_ids = [agent.id for agent in agents]

        exec_stats = self.repo.get_batched_execution_stats(agent_ids)
        durations = self.repo.get_latest_execution_durations(agent_ids)
        latest_tasks = self.repo.get_latest_tasks_with_progress(agent_ids)

        snapshots: list[AgentMonitoringSnapshot] = []
        for agent in agents:
            stats = exec_stats.get(agent.id, {"total": 0, "successful": 0, "failed": 0})
            duration_ms = durations.get(agent.id)
            task_info = latest_tasks.get(agent.id)

            runtime_attached = self.gateway.registry.has(agent.slug)
            runtime_healthy = True
            runtime_progress: int | None = None
            runtime_duration_ms: int | None = None

            if runtime_attached:
                health = await self.gateway.check_agent_health(agent.slug)
                runtime_healthy = health.healthy
                runtime_state = await self.gateway.get_agent_status(agent.slug)
                runtime_progress = runtime_state.progress
                if runtime_state.execution_time is not None:
                    runtime_duration_ms = int(round(runtime_state.execution_time * 1000))

            last_hb = _as_utc(agent.last_heartbeat_at)
            age_seconds = round((now - last_hb).total_seconds(), 2) if last_hb is not None else None
            is_stale = bool(
                agent.is_active
                and last_hb is not None
                and age_seconds is not None
                and age_seconds > threshold
            )

            if not agent.is_active or not runtime_attached or not runtime_healthy:
                online_status = "offline"
            elif is_stale:
                online_status = "stale"
            else:
                online_status = "online"

            task_snapshot = (
                CurrentTaskSnapshot(
                    task_id=task_info["task_id"],
                    workflow_id=task_info["workflow_id"],
                    title=task_info["title"],
                    status=task_info["status"],
                    progress_percent=task_info["progress_percent"],
                )
                if task_info is not None
                else None
            )
            progress = (
                runtime_progress
                if runtime_progress is not None and runtime_progress > 0
                else (task_info["progress_percent"] if task_info is not None else (100 if agent.status == "completed" else 0))
            )

            snapshots.append(
                AgentMonitoringSnapshot(
                    agent_id=agent.id,
                    slug=agent.slug,
                    name=agent.name,
                    framework=agent.framework,
                    role=agent.role,
                    is_active=agent.is_active,
                    online_status=online_status,
                    status=agent.status,
                    task_progress=progress,
                    current_task=task_snapshot,
                    execution_duration_ms=duration_ms if duration_ms is not None else runtime_duration_ms,
                    last_heartbeat_at=last_hb,
                    heartbeat_age_seconds=age_seconds,
                    is_stale=is_stale,
                    total_executions=stats["total"],
                    successful_executions=stats["successful"],
                    failed_executions=stats["failed"],
                )
            )
        return snapshots

    async def get_all_agent_monitoring(
        self,
        *,
        stale_threshold_seconds: int | None = None,
    ) -> AgentMonitoringListResponse:
        agents, _ = self.agent_repo.list_paginated(limit=200, offset=0)
        items = await self._build_snapshots(agents, stale_threshold_seconds=stale_threshold_seconds)
        online_count = sum(1 for i in items if i.online_status == "online")
        offline_count = sum(1 for i in items if i.online_status == "offline")
        stale_count = sum(1 for i in items if i.online_status == "stale")
        return AgentMonitoringListResponse(
            items=items,
            total=len(items),
            online_count=online_count,
            offline_count=offline_count,
            stale_count=stale_count,
            checked_at=datetime.now(timezone.utc),
        )

    async def get_agent_monitoring(
        self,
        identifier: str,
        *,
        stale_threshold_seconds: int | None = None,
    ) -> AgentMonitoringSnapshot:
        agent = self.agent_repo.get_by_identifier(identifier)
        if agent is None:
            raise NotFoundError(
                f"Agent '{identifier}' was not found.",
                details={"agent_id": identifier},
            )
        snapshots = await self._build_snapshots(
            [agent],
            stale_threshold_seconds=stale_threshold_seconds,
        )
        return snapshots[0]


class HeartbeatService:
    """Records agent heartbeats and detects stale or disconnected agents."""

    def __init__(
        self,
        monitoring_service: MonitoringService,
        monitoring_repo: MonitoringRepository,
        agent_repo: AgentRepository,
        *,
        ws_manager: WebSocketConnectionManager | None = None,
        miss_tracker: Any = None,
        stale_threshold_seconds: int = 60,
    ) -> None:
        self.monitoring_service = monitoring_service
        self.repo = monitoring_repo
        self.agent_repo = agent_repo
        self.ws_manager = ws_manager
        self.miss_tracker = miss_tracker
        self.stale_threshold_seconds = stale_threshold_seconds

    async def record_heartbeat(
        self,
        identifier: str,
        payload: HeartbeatRequest,
    ) -> HeartbeatResponse:
        agent = self.agent_repo.get_by_identifier(identifier)
        if agent is None:
            raise NotFoundError(
                f"Agent '{identifier}' was not found.",
                details={"agent_id": identifier},
            )

        now = datetime.now(timezone.utc)
        previous_status = agent.status
        updates: dict[str, Any] = {"last_heartbeat_at": now}
        if payload.status:
            updates["status"] = payload.status

        updated = self.agent_repo.update(agent, updates=updates)
        if hasattr(self, "miss_tracker") and self.miss_tracker is not None:
            self.miss_tracker.reset(updated.id)
        self.repo.record_event(
            agent_id=updated.id,
            workflow_id=None,
            event_type="agent.heartbeat",
            severity="info",
            payload={
                "slug": updated.slug,
                "status": updated.status,
                "task_progress": payload.task_progress,
                "details": payload.details,
            },
            occurred_at=now,
        )

        if self.ws_manager is not None:
            await self.ws_manager.broadcast(
                "dashboard",
                "agent.heartbeat",
                {
                    "agent_id": str(updated.id),
                    "slug": updated.slug,
                    "status": updated.status,
                    "task_progress": payload.task_progress,
                    "last_heartbeat_at": now.isoformat(),
                },
            )
            if payload.status and payload.status != previous_status:
                await self.ws_manager.broadcast(
                    "dashboard",
                    "agent.status_changed",
                    {
                        "agent_id": str(updated.id),
                        "slug": updated.slug,
                        "previous_status": previous_status,
                        "status": updated.status,
                    },
                )

        return HeartbeatResponse(
            agent_id=updated.id,
            slug=updated.slug,
            online_status="online" if updated.is_active else "offline",
            status=updated.status,
            last_heartbeat_at=now,
        )

    async def sweep_stale_and_offline_agents(
        self,
        *,
        stale_threshold_seconds: int | None = None,
    ) -> StaleHeartbeatSweepResponse:
        threshold = stale_threshold_seconds or self.stale_threshold_seconds
        overview = await self.monitoring_service.get_all_agent_monitoring(
            stale_threshold_seconds=threshold
        )
        stale_agents: list[AgentMonitoringSnapshot] = []
        offline_agents: list[AgentMonitoringSnapshot] = []

        for item in overview.items:
            if item.is_stale:
                stale_agents.append(item)
                msg = (
                    f"Stale heartbeat detected for agent '{item.slug}' "
                    f"(age={item.heartbeat_age_seconds}s > {threshold}s)."
                )
                self.repo.create_logs_batch(
                    [
                        {
                            "agent_id": item.agent_id,
                            "level": "WARNING",
                            "source": "heartbeat-monitor",
                            "message": msg,
                            "context_data": {
                                "slug": item.slug,
                                "heartbeat_age_seconds": item.heartbeat_age_seconds,
                                "threshold_seconds": threshold,
                            },
                        }
                    ]
                )
                self.repo.record_event(
                    agent_id=item.agent_id,
                    workflow_id=None,
                    event_type="agent.heartbeat_stale",
                    severity="warning",
                    payload={
                        "slug": item.slug,
                        "heartbeat_age_seconds": item.heartbeat_age_seconds,
                    },
                )
                if self.ws_manager is not None:
                    await self.ws_manager.broadcast(
                        "dashboard",
                        "failure.alert",
                        {
                            "alert_type": "stale_heartbeat",
                            "severity": "warning",
                            "agent_id": str(item.agent_id),
                            "slug": item.slug,
                            "message": msg,
                        },
                    )
            elif item.online_status == "offline":
                offline_agents.append(item)
                if self.ws_manager is not None:
                    await self.ws_manager.broadcast(
                        "dashboard",
                        "agent.status_changed",
                        {
                            "agent_id": str(item.agent_id),
                            "slug": item.slug,
                            "online_status": "offline",
                            "status": item.status,
                        },
                    )

        return StaleHeartbeatSweepResponse(
            stale_threshold_seconds=threshold,
            checked_at=overview.checked_at,
            stale_agents=stale_agents,
            offline_agents=offline_agents,
        )
