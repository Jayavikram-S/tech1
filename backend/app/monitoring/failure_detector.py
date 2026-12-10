"""Operational failure detection and NetworkX dependency impact service."""

from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

import networkx as nx

from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.models import FailureRecord, Task, Workflow, WorkflowStage
from app.orchestration import DEFAULT_SDLC_DEPENDENCIES, DependencyEdge, DependencyManager
from app.orchestration.dependency_analysis import DependencyAnalysisEngine
from app.repositories.failure_repository import FailureRepository
from app.repositories.monitoring_repository import MonitoringRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.failure import (
    AgentDependencyListResponse,
    AgentDependencyRecordRead,
    BlockedTaskSummary,
    DependencyGraphEdgeRead,
    DependencyGraphNodeRead,
    FailureDetectionSweepRequest,
    FailureDetectionSweepResponse,
    FailureImpactResponse,
    FailureListResponse,
    FailureRead,
    ImpactedNodeSummary,
    WorkflowDependencyGraphResponse,
)
from app.websocket.manager import WebSocketConnectionManager

logger = get_logger("nexus.failure_detector")


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class HeartbeatMissTracker:
    """Tracks consecutive missed heartbeats to avoid false alarms on brief hiccups."""

    def __init__(self) -> None:
        self._miss_counts: dict[uuid.UUID, int] = {}

    def record_miss(self, agent_id: uuid.UUID) -> int:
        count = self._miss_counts.get(agent_id, 0) + 1
        self._miss_counts[agent_id] = count
        return count

    def reset(self, agent_id: uuid.UUID) -> None:
        self._miss_counts.pop(agent_id, None)

    def get(self, agent_id: uuid.UUID) -> int:
        return self._miss_counts.get(agent_id, 0)


class FailureDetectionService:
    """Detects execution, timeout, heartbeat, dependency, blocked, and repeated failures."""

    def __init__(
        self,
        failure_repo: FailureRepository,
        workflow_repo: WorkflowRepository,
        monitoring_repo: MonitoringRepository,
        *,
        ws_manager: WebSocketConnectionManager | None = None,
        miss_tracker: HeartbeatMissTracker | None = None,
        analysis_engine: DependencyAnalysisEngine | None = None,
        task_timeout_seconds: int = 300,
        heartbeat_stale_seconds: int = 60,
        heartbeat_miss_tolerance: int = 2,
        repeated_failure_threshold: int = 3,
        repeated_failure_window_minutes: int = 60,
    ) -> None:
        self.repo = failure_repo
        self.workflow_repo = workflow_repo
        self.monitoring_repo = monitoring_repo
        self.ws_manager = ws_manager
        self.miss_tracker = miss_tracker or HeartbeatMissTracker()
        self.analysis = analysis_engine or DependencyAnalysisEngine()
        self.task_timeout_seconds = task_timeout_seconds
        self.heartbeat_stale_seconds = heartbeat_stale_seconds
        self.heartbeat_miss_tolerance = heartbeat_miss_tolerance
        self.repeated_failure_threshold = repeated_failure_threshold
        self.repeated_failure_window_minutes = repeated_failure_window_minutes

    def _extract_edges(self, workflow: Workflow) -> list[DependencyEdge]:
        raw = (workflow.metadata_json or {}).get("stage_dependencies")
        if isinstance(raw, list):
            return [
                DependencyEdge(
                    source_stage_key=item["source_stage_key"],
                    target_stage_key=item["target_stage_key"],
                    dependency_type=item.get("dependency_type", "hard"),
                    condition=item.get("condition"),
                )
                for item in raw
            ]
        return list(DEFAULT_SDLC_DEPENDENCIES)

    def list_failures(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        workflow_id: uuid.UUID | None = None,
        agent_id: uuid.UUID | None = None,
        severity: str | None = None,
        error_code: str | None = None,
        is_resolved: bool | None = None,
        search: str | None = None,
    ) -> FailureListResponse:
        items, total = self.repo.list_failures(
            limit=limit,
            offset=offset,
            workflow_id=workflow_id,
            agent_id=agent_id,
            severity=severity,
            error_code=error_code,
            is_resolved=is_resolved,
            search=search,
        )
        return FailureListResponse(items=items, total=total, limit=limit, offset=offset)

    def get_failure(self, failure_id: uuid.UUID) -> FailureRecord:
        record = self.repo.get_failure_by_id(failure_id)
        if record is None:
            raise NotFoundError(
                f"Failure record '{failure_id}' was not found.",
                details={"failure_id": str(failure_id)},
            )
        return record

    def resolve_failure(
        self,
        failure_id: uuid.UUID,
        *,
        resolution_notes: str | None = None,
    ) -> FailureRecord:
        record = self.get_failure(failure_id)
        return self.repo.resolve_failure(record, resolution_notes=resolution_notes)

    def list_dependencies(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        workflow_id: uuid.UUID | None = None,
        source_agent_id: uuid.UUID | None = None,
        target_agent_id: uuid.UUID | None = None,
        dependency_type: str | None = None,
        is_active: bool | None = None,
    ) -> AgentDependencyListResponse:
        rows, total = self.repo.list_dependencies(
            limit=limit,
            offset=offset,
            workflow_id=workflow_id,
            source_agent_id=source_agent_id,
            target_agent_id=target_agent_id,
            dependency_type=dependency_type,
            is_active=is_active,
        )
        agent_ids = {r.source_agent_id for r in rows} | {r.target_agent_id for r in rows}
        agents_map = self.repo.get_agents_map(agent_ids)
        items = [
            AgentDependencyRecordRead(
                id=r.id,
                workflow_id=r.workflow_id,
                source_agent_id=r.source_agent_id,
                source_agent_slug=agents_map[r.source_agent_id].slug if r.source_agent_id in agents_map else None,
                source_agent_name=agents_map[r.source_agent_id].name if r.source_agent_id in agents_map else None,
                target_agent_id=r.target_agent_id,
                target_agent_slug=agents_map[r.target_agent_id].slug if r.target_agent_id in agents_map else None,
                target_agent_name=agents_map[r.target_agent_id].name if r.target_agent_id in agents_map else None,
                dependency_type=r.dependency_type,
                condition=r.condition,
                is_active=r.is_active,
                created_at=r.created_at,
            )
            for r in rows
        ]
        return AgentDependencyListResponse(items=items, total=total, limit=limit, offset=offset)

    def get_workflow_dependency_graph(self, workflow_id: uuid.UUID) -> WorkflowDependencyGraphResponse:
        workflow = self.workflow_repo.get_by_id(workflow_id)
        if workflow is None:
            raise NotFoundError(
                f"Workflow '{workflow_id}' was not found.",
                details={"workflow_id": str(workflow_id)},
            )
        stage_keys = [s.stage_key for s in workflow.stages]
        edges = self._extract_edges(workflow)
        graph = self.analysis.build_workflow_graph(stage_keys, edges)

        agent_ids = {s.agent_id for s in workflow.stages if s.agent_id is not None}
        agents_map = self.repo.get_agents_map(agent_ids)
        stage_info = {
            s.stage_key: {
                "stage_name": s.name,
                "stage_order": s.stage_order,
                "status": s.status,
                "progress_percent": s.progress_percent,
                "agent_id": s.agent_id,
                "agent_slug": agents_map[s.agent_id].slug if s.agent_id in agents_map else None,
                "agent_name": agents_map[s.agent_id].name if s.agent_id in agents_map else None,
            }
            for s in workflow.stages
        }
        summary = self.analysis.summarize_graph(graph, stage_info)
        return WorkflowDependencyGraphResponse(
            workflow_id=workflow.id,
            project_key=workflow.project_key,
            project_name=workflow.project_name,
            workflow_status=workflow.status,
            is_acyclic=summary["is_acyclic"],
            nodes=[DependencyGraphNodeRead(**node) for node in summary["nodes"]],
            edges=[DependencyGraphEdgeRead(**edge) for edge in summary["edges"]],
            execution_layers=summary["execution_layers"],
            blocked_stages=summary["blocked_stages"],
            critical_path=summary["critical_path"],
        )

    def get_failure_impact(self, failure_id: uuid.UUID) -> FailureImpactResponse:
        record = self.get_failure(failure_id)
        failed_agent_name: str | None = None
        if record.agent_id is not None:
            agents_map = self.repo.get_agents_map({record.agent_id})
            if record.agent_id in agents_map:
                failed_agent_name = agents_map[record.agent_id].name

        # Case 1: Workflow-scoped failure -> analyze full workflow DAG
        if record.workflow_id is not None:
            workflow = self.workflow_repo.get_by_id(record.workflow_id)
            if workflow is not None:
                stages = workflow.stages
                stage_keys = [s.stage_key for s in stages]
                edges = self._extract_edges(workflow)
                graph = self.analysis.build_workflow_graph(stage_keys, edges)
                stage_statuses = {s.stage_key: s.status for s in stages}
                stage_names = {s.stage_key: s.name for s in stages}

                failed_stage: WorkflowStage | None = None
                if record.task_id is not None:
                    tasks = self.repo.get_tasks_for_workflow(workflow.id)
                    matched_task = next((t for t in tasks if t.id == record.task_id), None)
                    if matched_task is not None and matched_task.stage_id is not None:
                        failed_stage = next((s for s in stages if s.id == matched_task.stage_id), None)
                if failed_stage is None and record.agent_id is not None:
                    failed_stage = next(
                        (s for s in stages if s.agent_id == record.agent_id and s.status == "failed"),
                        None,
                    ) or next((s for s in stages if s.agent_id == record.agent_id), None)

                if failed_stage is not None:
                    impact = self.analysis.analyze_stage_failure(
                        graph,
                        failed_stage.stage_key,
                        stage_statuses,
                        stage_names=stage_names,
                        error_message=record.error_message,
                    )
                    agent_ids = {s.agent_id for s in stages if s.agent_id is not None}
                    agents_map = self.repo.get_agents_map(agent_ids)
                    stage_map = {s.stage_key: s for s in stages}
                    direct_set = set(impact.direct_impacted_stages)

                    impacted_nodes = []
                    for key in impact.all_impacted_stages:
                        st = stage_map[key]
                        ag = agents_map.get(st.agent_id) if st.agent_id else None
                        impacted_nodes.append(
                            ImpactedNodeSummary(
                                stage_key=st.stage_key,
                                stage_name=st.name,
                                agent_id=st.agent_id,
                                agent_slug=ag.slug if ag else None,
                                agent_name=ag.name if ag else None,
                                impact_type="direct" if key in direct_set else "indirect",
                                status=st.status,
                            )
                        )

                    tasks = self.repo.get_tasks_for_workflow(workflow.id)
                    impacted_stage_ids = {stage_map[k].id for k in impact.all_impacted_stages}
                    blocked_tasks = [
                        BlockedTaskSummary(
                            task_id=t.id,
                            title=t.title,
                            status=t.status,
                            assigned_agent_id=t.assigned_agent_id,
                        )
                        for t in tasks
                        if t.status == "blocked" or (t.stage_id in impacted_stage_ids)
                    ]

                    return FailureImpactResponse(
                        failure=FailureRead.model_validate(record),
                        failed_agent_name=failed_agent_name,
                        failed_stage_key=failed_stage.stage_key,
                        direct_impacted_stages=impact.direct_impacted_stages,
                        indirect_impacted_stages=impact.indirect_impacted_stages,
                        impacted_agents=impacted_nodes,
                        blocked_tasks=blocked_tasks,
                        safe_to_continue_stages=impact.safe_to_continue_stages,
                        explanation=impact.explanation,
                        recovery_steps=record.recovery_steps or impact.recovery_steps,
                    )

        # Case 2: Standalone agent failure -> analyze global AgentDependency graph
        deps, _ = self.repo.list_dependencies(limit=500, offset=0, is_active=True)
        graph = nx.DiGraph()
        for dep in deps:
            graph.add_edge(dep.source_agent_id, dep.target_agent_id, dependency_type=dep.dependency_type)

        impacted_nodes: list[ImpactedNodeSummary] = []
        if record.agent_id is not None and record.agent_id in graph:
            direct_ids = set(graph.successors(record.agent_id))
            all_ids = set(nx.descendants(graph, record.agent_id))
            agents_map = self.repo.get_agents_map(all_ids)
            for aid in sorted(all_ids, key=str):
                ag = agents_map.get(aid)
                impacted_nodes.append(
                    ImpactedNodeSummary(
                        agent_id=aid,
                        agent_slug=ag.slug if ag else None,
                        agent_name=ag.name if ag else None,
                        impact_type="direct" if aid in direct_ids else "indirect",
                        status="blocked",
                    )
                )

        explanation = (
            record.root_cause
            or f"{failed_agent_name or 'Agent'} failed ({record.error_code}): {record.error_message}"
        )
        return FailureImpactResponse(
            failure=FailureRead.model_validate(record),
            failed_agent_name=failed_agent_name,
            impacted_agents=impacted_nodes,
            explanation=explanation,
            recovery_steps=record.recovery_steps or [
                "Inspect agent logs and error trace",
                "Resolve root cause and restart agent",
            ],
        )

    async def _broadcast_failure_alert(self, record: FailureRecord) -> None:
        if self.ws_manager is None:
            return
        await self.ws_manager.broadcast(
            "dashboard",
            "failure.alert",
            {
                "failure_id": str(record.id),
                "workflow_id": str(record.workflow_id) if record.workflow_id else None,
                "agent_id": str(record.agent_id) if record.agent_id else None,
                "error_code": record.error_code,
                "severity": record.severity,
                "message": record.error_message,
            },
        )

    async def run_detection_sweep(
        self,
        payload: FailureDetectionSweepRequest | None = None,
    ) -> FailureDetectionSweepResponse:
        """Scan for task timeouts, missing heartbeats (with transient tolerance), stage/dependency blocks, and repeated failures."""
        req = payload or FailureDetectionSweepRequest()
        timeout_sec = req.task_timeout_seconds or self.task_timeout_seconds
        stale_sec = req.heartbeat_stale_seconds or self.heartbeat_stale_seconds
        miss_tolerance = req.heartbeat_miss_tolerance or self.heartbeat_miss_tolerance
        repeat_threshold = req.repeated_failure_threshold or self.repeated_failure_threshold
        repeat_window_min = req.repeated_failure_window_minutes or self.repeated_failure_window_minutes

        now = datetime.now(timezone.utc)
        detected: list[FailureRecord] = []
        transient_warnings: list[dict[str, Any]] = []
        timed_out_task_ids: list[uuid.UUID] = []
        blocked_task_ids: list[uuid.UUID] = []
        repeated_agent_ids: list[uuid.UUID] = []

        # 1. Detect Task Timeouts
        for task in self.repo.get_running_tasks():
            started = _as_utc(task.started_at)
            if started is not None:
                elapsed = (now - started).total_seconds()
                if elapsed > timeout_sec:
                    timed_out_task_ids.append(task.id)
                    task.status = "failed"
                    task.completed_at = now
                    if task.stage_id is not None:
                        wf = self.workflow_repo.get_by_id(task.workflow_id)
                        if wf is not None:
                            st = next((s for s in wf.stages if s.id == task.stage_id), None)
                            if st is not None:
                                st.status = "failed"
                                st.status_summary = f"Task timed out after {int(elapsed)}s"
                    if not self.repo.has_unresolved_failure(error_code="TASK_TIMEOUT", task_id=task.id):
                        rec = self.repo.create_failure(
                            workflow_id=task.workflow_id,
                            agent_id=task.assigned_agent_id,
                            task_id=task.id,
                            execution_id=None,
                            severity="high",
                            error_code="TASK_TIMEOUT",
                            error_message=f"Task '{task.title}' exceeded timeout ({int(elapsed)}s > {timeout_sec}s).",
                            root_cause="Execution exceeded configured TASK_TIMEOUT_SECONDS threshold.",
                            recovery_steps=[
                                "Inspect agent runtime logs for hangs or slow external calls",
                                "Increase TASK_TIMEOUT_SECONDS or retry the task",
                            ],
                        )
                        detected.append(rec)
                        await self._broadcast_failure_alert(rec)

        # 2. Detect Missing Heartbeats (with anti-flapping transient tolerance)
        for agent in self.repo.get_active_agents():
            last_hb = _as_utc(agent.last_heartbeat_at)
            if last_hb is None:
                continue
            age = (now - last_hb).total_seconds()
            if age <= stale_sec:
                self.miss_tracker.reset(agent.id)
                continue

            miss_count = self.miss_tracker.record_miss(agent.id)
            if miss_count < miss_tolerance:
                # Temporary interruption -> log transient warning without false FailureRecord
                msg = (
                    f"Transient heartbeat miss {miss_count}/{miss_tolerance} for agent '{agent.slug}' "
                    f"(age={round(age, 1)}s)."
                )
                transient_warnings.append(
                    {
                        "agent_id": str(agent.id),
                        "slug": agent.slug,
                        "miss_count": miss_count,
                        "tolerance": miss_tolerance,
                        "age_seconds": round(age, 1),
                        "message": msg,
                    }
                )
                self.monitoring_repo.create_logs_batch(
                    [{"agent_id": agent.id, "level": "WARNING", "source": "failure-detector", "message": msg}]
                )
                continue

            # Persistent missing heartbeat confirmed
            if not self.repo.has_unresolved_failure(error_code="MISSING_HEARTBEAT", agent_id=agent.id):
                rec = self.repo.create_failure(
                    workflow_id=None,
                    agent_id=agent.id,
                    task_id=None,
                    execution_id=None,
                    severity="high",
                    error_code="MISSING_HEARTBEAT",
                    error_message=(
                        f"Agent '{agent.slug}' missed {miss_count} consecutive heartbeat checks "
                        f"(last seen {int(age)}s ago)."
                    ),
                    root_cause="Agent process disconnected or unresponsive beyond HEARTBEAT_MISS_TOLERANCE.",
                    recovery_steps=[
                        f"Verify runtime connectivity for {agent.name}",
                        "Restart agent worker or re-establish heartbeat",
                    ],
                )
                detected.append(rec)
                await self._broadcast_failure_alert(rec)

        # 3. Detect Failed Stages + Dependency/Blocked Downstream Tasks
        checked_workflows: set[uuid.UUID] = set()
        for stage in self.repo.get_failed_stages_without_failure_record():
            if stage.workflow_id in checked_workflows:
                continue
            checked_workflows.add(stage.workflow_id)
            wf = self.workflow_repo.get_by_id(stage.workflow_id)
            if wf is None:
                continue
            stage_keys = [s.stage_key for s in wf.stages]
            edges = self._extract_edges(wf)
            graph = self.analysis.build_workflow_graph(stage_keys, edges)
            stage_statuses = {s.stage_key: s.status for s in wf.stages}
            blocked_keys = DependencyManager().compute_blocked_stages(graph, stage_statuses)
            blocked_stage_ids = set()
            for s in wf.stages:
                if s.stage_key in blocked_keys:
                    blocked_stage_ids.add(s.id)
                    if s.status != "blocked":
                        s.status = "blocked"
                        s.status_summary = "Blocked by upstream dependency failure"

            for t in self.repo.get_tasks_for_workflow(wf.id):
                if t.stage_id in blocked_stage_ids and t.status in {"pending", "queued"}:
                    t.status = "blocked"
                    blocked_task_ids.append(t.id)

            if blocked_keys and not self.repo.has_unresolved_failure(
                error_code="DEPENDENCY_FAILURE", workflow_id=wf.id
            ):
                rec = self.repo.create_failure(
                    workflow_id=wf.id,
                    agent_id=stage.agent_id,
                    task_id=None,
                    execution_id=None,
                    severity="high",
                    error_code="DEPENDENCY_FAILURE",
                    error_message=(
                        f"Stage '{stage.name}' failure blocked {len(blocked_keys)} downstream stage(s): "
                        + ", ".join(sorted(blocked_keys))
                    ),
                    root_cause=f"Upstream stage '{stage.stage_key}' failed, halting dependent stages.",
                    impacted_agents=sorted(blocked_keys),
                    recovery_steps=[
                        f"Resolve failure in stage '{stage.name}'",
                        "Resume workflow once prerequisite stage completes",
                    ],
                )
                detected.append(rec)
                await self._broadcast_failure_alert(rec)

        # 4. Detect Repeated Execution Failures
        since = now - timedelta(minutes=repeat_window_min)
        fail_counts = self.repo.get_recent_failed_execution_counts(since)
        agents_map = self.repo.get_agents_map(set(fail_counts.keys()))
        for agent_id, count in fail_counts.items():
            if count >= repeat_threshold:
                repeated_agent_ids.append(agent_id)
                if not self.repo.has_unresolved_failure(
                    error_code="REPEATED_EXECUTION_FAILURE", agent_id=agent_id
                ):
                    ag = agents_map.get(agent_id)
                    label = ag.name if ag else str(agent_id)
                    rec = self.repo.create_failure(
                        workflow_id=None,
                        agent_id=agent_id,
                        task_id=None,
                        execution_id=None,
                        severity="critical",
                        error_code="REPEATED_EXECUTION_FAILURE",
                        error_message=(
                            f"Agent '{label}' failed {count} times within the last {repeat_window_min} minute(s)."
                        ),
                        root_cause="Recurring execution failures indicate systemic configuration or upstream outage.",
                        recovery_steps=[
                            f"Pause automated retries for {label}",
                            "Inspect recent stack traces and external service credentials",
                            "Require human approval before resuming",
                        ],
                    )
                    detected.append(rec)
                    await self._broadcast_failure_alert(rec)

        return FailureDetectionSweepResponse(
            checked_at=now,
            detected_failures=[FailureRead.model_validate(f) for f in detected],
            transient_warnings=transient_warnings,
            timed_out_task_ids=timed_out_task_ids,
            blocked_task_ids=blocked_task_ids,
            repeated_failure_agent_ids=repeated_agent_ids,
        )
