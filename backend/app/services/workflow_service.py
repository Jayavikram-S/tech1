"""Workflow orchestration service coordinating NetworkX DAGs, scheduler, DB, and agents."""

import asyncio
from datetime import datetime, timezone
from typing import Any
import uuid

from app.core.exceptions import ConflictError, NotFoundError, ServiceUnavailableError, ValidationError
from app.core.logging import get_logger
from app.integrations.agents import AgentExecutionState, AgentFramework, AgentTaskRequest
from app.models import Agent, Workflow, WorkflowStage
from app.monitoring.cost_calculator import CostCalculatorService
from app.orchestration import (
    DEFAULT_SDLC_DEPENDENCIES,
    DEFAULT_SDLC_STAGES,
    DependencyEdge,
    DependencyManager,
    TaskScheduler,
)
from app.orchestration.dependency_analysis import DependencyAnalysisEngine
from app.repositories.agent_repository import AgentRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.workflow import (
    StageExecutionOverride,
    TaskListResponse,
    WorkflowCreate,
    WorkflowDependenciesUpdate,
    WorkflowDependencyInput,
    WorkflowDependencyRead,
    WorkflowDetailRead,
    WorkflowExecutionHistoryListResponse,
    WorkflowListResponse,
    WorkflowRunRequest,
    WorkflowRunResponse,
    WorkflowStageRead,
    WorkflowStageRunRequest,
)
from app.services.agent_gateway import AgentIntegrationGateway
from app.services.agent_service import AdapterFactory
from app.websocket.manager import WebSocketConnectionManager

logger = get_logger("nexus.workflow_service")


class WorkflowControlRegistry:
    """Tracks pause/cancel asyncio signals for active workflow executions."""

    def __init__(self) -> None:
        self._controls: dict[uuid.UUID, tuple[asyncio.Event, asyncio.Event]] = {}

    def register(self, workflow_id: uuid.UUID) -> tuple[asyncio.Event, asyncio.Event]:
        pause_ev, cancel_ev = asyncio.Event(), asyncio.Event()
        self._controls[workflow_id] = (pause_ev, cancel_ev)
        return pause_ev, cancel_ev

    def unregister(self, workflow_id: uuid.UUID) -> None:
        self._controls.pop(workflow_id, None)

    def request_pause(self, workflow_id: uuid.UUID) -> bool:
        pair = self._controls.get(workflow_id)
        if pair is None:
            return False
        pair[0].set()
        return True

    def request_cancel(self, workflow_id: uuid.UUID) -> bool:
        pair = self._controls.get(workflow_id)
        if pair is None:
            return False
        pair[1].set()
        return True


class WorkflowService:
    """Manages 10-stage SDLC workflows, dependencies, parallel execution, and failures."""

    def __init__(
        self,
        workflow_repo: WorkflowRepository,
        agent_repo: AgentRepository,
        gateway: AgentIntegrationGateway,
        *,
        adapter_factory: AdapterFactory | None = None,
        control_registry: WorkflowControlRegistry | None = None,
        dependency_manager: DependencyManager | None = None,
        ws_manager: WebSocketConnectionManager | None = None,
        cost_calculator: CostCalculatorService | None = None,
    ) -> None:
        self.repo = workflow_repo
        self.agent_repo = agent_repo
        self.gateway = gateway
        self._adapter_factory = adapter_factory
        self._controls = control_registry or WorkflowControlRegistry()
        self.dep_manager = dependency_manager or DependencyManager()
        self.ws_manager = ws_manager
        self.cost_calculator = cost_calculator or CostCalculatorService()

    def _get_workflow_or_404(self, workflow_id: uuid.UUID) -> Workflow:
        workflow = self.repo.get_by_id(workflow_id)
        if workflow is None:
            raise NotFoundError(
                f"Workflow '{workflow_id}' was not found.",
                details={"workflow_id": str(workflow_id)},
            )
        return workflow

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

    def _to_edges(self, deps: list[WorkflowDependencyInput] | None) -> list[DependencyEdge]:
        if deps is None:
            return list(DEFAULT_SDLC_DEPENDENCIES)
        return [
            DependencyEdge(
                source_stage_key=d.source_stage_key,
                target_stage_key=d.target_stage_key,
                dependency_type=d.dependency_type,
                condition=d.condition,
            )
            for d in deps
        ]

    def _resolve_or_provision_stage_agent(
        self,
        *,
        stage_key: str,
        stage_name: str,
        stage_role: str,
        stage_desc: str,
        explicit_identifier: str | None,
        auto_provision: bool,
    ) -> Agent | None:
        if explicit_identifier:
            agent = self.agent_repo.get_by_identifier(explicit_identifier)
            if agent is None:
                raise NotFoundError(
                    f"Assigned agent '{explicit_identifier}' for stage '{stage_key}' was not found.",
                    details={"stage_key": stage_key, "agent_identifier": explicit_identifier},
                )
            return agent

        existing = self.agent_repo.get_by_slug(stage_key)
        if existing is not None:
            return existing

        if not auto_provision:
            return None

        agent = self.agent_repo.create(
            slug=stage_key,
            name=f"{stage_name} Agent",
            framework=AgentFramework.MOCK.value,
            role=stage_role,
            description=stage_desc,
            version="1.0.0",
            endpoint_ref=None,
            config_metadata={"provisioned_for_stage": stage_key},
            is_active=True,
            capabilities=[{"capability_name": f"execute_{stage_role}", "is_enabled": True}],
        )
        if self._adapter_factory is not None and not self.gateway.registry.has(agent.slug):
            adapter = self._adapter_factory(agent)
            if adapter is not None:
                self.gateway.register_agent(adapter, replace=True)
        return agent

    def _build_detail(self, workflow: Workflow) -> WorkflowDetailRead:
        stage_keys = [st.stage_key for st in workflow.stages]
        edges = self._extract_edges(workflow)
        graph = self.dep_manager.build_graph(stage_keys, edges)
        layers = self.dep_manager.get_execution_layers(graph)
        stage_statuses = {st.stage_key: st.status for st in workflow.stages}
        stage_agent_map = {st.stage_key: st.agent_id for st in workflow.stages}
        blocked = sorted(
            {st.stage_key for st in workflow.stages if st.status == "blocked"}
            | self.dep_manager.compute_blocked_stages(graph, stage_statuses)
        )

        dep_reads = [
            WorkflowDependencyRead(
                source_stage_key=e.source_stage_key,
                target_stage_key=e.target_stage_key,
                source_agent_id=stage_agent_map.get(e.source_stage_key),
                target_agent_id=stage_agent_map.get(e.target_stage_key),
                dependency_type=e.dependency_type,
                condition=e.condition,
            )
            for e in edges
        ]

        return WorkflowDetailRead(
            id=workflow.id,
            project_key=workflow.project_key,
            project_name=workflow.project_name,
            name=workflow.name,
            description=workflow.description,
            status=workflow.status,
            progress_percent=workflow.progress_percent,
            created_by_id=workflow.created_by_id,
            started_at=workflow.started_at,
            completed_at=workflow.completed_at,
            metadata_json=workflow.metadata_json,
            created_at=workflow.created_at,
            updated_at=workflow.updated_at,
            stages=[WorkflowStageRead.model_validate(s) for s in workflow.stages],
            dependencies=dep_reads,
            execution_layers=layers,
            blocked_stages=blocked,
        )

    def create_workflow(self, payload: WorkflowCreate) -> WorkflowDetailRead:
        stage_keys = [tpl.stage_key for tpl in DEFAULT_SDLC_STAGES]
        unknown_assigned = set(payload.stage_assignments.keys()) - set(stage_keys)
        if unknown_assigned:
            raise ValidationError(
                f"Unknown stage key(s) in stage_assignments: {sorted(unknown_assigned)}",
                details={"unknown_stages": sorted(unknown_assigned)},
            )

        edges = self._to_edges(payload.dependencies)
        self.dep_manager.build_graph(stage_keys, edges)

        stage_defs: list[dict[str, Any]] = []
        for tpl in DEFAULT_SDLC_STAGES:
            agent = self._resolve_or_provision_stage_agent(
                stage_key=tpl.stage_key,
                stage_name=tpl.name,
                stage_role=tpl.role,
                stage_desc=tpl.description,
                explicit_identifier=payload.stage_assignments.get(tpl.stage_key),
                auto_provision=payload.auto_provision_agents,
            )
            stage_defs.append(
                {
                    "stage_key": tpl.stage_key,
                    "name": tpl.name,
                    "stage_order": tpl.stage_order,
                    "agent_id": agent.id if agent is not None else None,
                    "status_summary": "Awaiting prerequisites",
                }
            )

        workflow = self.repo.create_workflow(
            project_key=payload.project_key,
            project_name=payload.project_name,
            name=payload.name,
            description=payload.description,
            stages=stage_defs,
            edges=edges,
            metadata_json=payload.metadata_json,
        )
        logger.info("Created 10-stage workflow id=%s project=%s", workflow.id, workflow.project_key)
        return self._build_detail(workflow)

    def list_workflows(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        project_key: str | None = None,
        status: str | None = None,
        search: str | None = None,
    ) -> WorkflowListResponse:
        items, total = self.repo.list_paginated(
            limit=limit,
            offset=offset,
            project_key=project_key,
            status=status,
            search=search,
        )
        return WorkflowListResponse(items=items, total=total, limit=limit, offset=offset)

    def get_workflow_detail(self, workflow_id: uuid.UUID) -> WorkflowDetailRead:
        workflow = self._get_workflow_or_404(workflow_id)
        return self._build_detail(workflow)

    def assign_stage_agent(
        self,
        workflow_id: uuid.UUID,
        stage_key: str,
        agent_identifier: str,
    ) -> WorkflowDetailRead:
        workflow = self._get_workflow_or_404(workflow_id)
        stage = self.repo.get_stage(workflow.id, stage_key)
        if stage is None:
            raise NotFoundError(
                f"Stage '{stage_key}' was not found in workflow '{workflow_id}'.",
                details={"workflow_id": str(workflow_id), "stage_key": stage_key},
            )
        agent = self.agent_repo.get_by_identifier(agent_identifier)
        if agent is None:
            raise NotFoundError(
                f"Agent '{agent_identifier}' was not found.",
                details={"agent_identifier": agent_identifier},
            )
        self.repo.update_stage(stage, agent_id=agent.id)
        refreshed = self._get_workflow_or_404(workflow_id)
        edges = self._extract_edges(refreshed)
        updated = self.repo.replace_dependencies(refreshed, edges)
        return self._build_detail(updated)

    def update_dependencies(
        self,
        workflow_id: uuid.UUID,
        payload: WorkflowDependenciesUpdate,
    ) -> WorkflowDetailRead:
        workflow = self._get_workflow_or_404(workflow_id)
        stage_keys = [st.stage_key for st in workflow.stages]
        edges = self._to_edges(payload.dependencies)
        self.dep_manager.build_graph(stage_keys, edges)
        updated = self.repo.replace_dependencies(workflow, edges)
        return self._build_detail(updated)

    def _ensure_stage_adapter_key(self, stage: WorkflowStage) -> tuple[Agent, str]:
        if stage.agent_id is None:
            raise ServiceUnavailableError(
                f"Stage '{stage.stage_key}' has no assigned agent.",
                details={"stage_key": stage.stage_key},
            )
        agent = self.agent_repo.get_by_id(stage.agent_id)
        if agent is None:
            raise NotFoundError(f"Assigned agent '{stage.agent_id}' not found.")
        if not agent.is_active:
            raise ConflictError(
                f"Assigned agent '{agent.slug}' for stage '{stage.stage_key}' is deactivated.",
                details={"stage_key": stage.stage_key, "agent_slug": agent.slug},
            )

        if self.gateway.registry.has(agent.slug):
            return agent, agent.slug
        if self.gateway.registry.has(str(agent.id)):
            return agent, str(agent.id)
        if self._adapter_factory is not None:
            adapter = self._adapter_factory(agent)
            if adapter is not None:
                self.gateway.register_agent(adapter, replace=True)
                return agent, adapter.get_registration().slug

        raise ServiceUnavailableError(
            f"No runtime adapter attached for stage '{stage.stage_key}' agent '{agent.slug}'.",
            details={"stage_key": stage.stage_key, "agent_slug": agent.slug},
        )

    def _persist_stage_execution_result(
        self,
        *,
        workflow: Workflow,
        stage: WorkflowStage,
        agent: Agent,
        task_id: uuid.UUID,
        correlation_id: str,
        input_payload: dict[str, Any],
        state: AgentExecutionState,
    ) -> None:
        now = datetime.now(timezone.utc)
        outcome = state.status.value
        progress = 100 if outcome == "completed" else state.progress
        summary = (
            str((state.output or {}).get("summary") or f"{stage.name} completed")
            if outcome == "completed"
            else (state.error_message or f"{stage.name} {outcome}")
        )

        self.repo.update_stage(
            stage,
            status=outcome,
            progress_percent=progress,
            status_summary=summary[:255],
            started_at=state.started_at or stage.started_at or now,
            completed_at=state.completed_at or now,
        )

        task_row = next((t for t in workflow.tasks if t.id == task_id), None)
        if task_row is not None:
            self.repo.update_task(
                task_row,
                status=outcome,
                output_payload=state.output,
                completed_at=state.completed_at or now,
            )

        self.agent_repo.update(
            agent,
            updates={"status": outcome, "last_heartbeat_at": now},
        )

        duration_ms = (
            int(round(state.execution_time * 1000))
            if state.execution_time is not None
            else None
        )
        cost_attr = self.cost_calculator.resolve_execution_cost(
            provider=agent.framework,
            state=state,
        )
        execution = self.agent_repo.record_execution(
            agent=agent,
            workflow_id=workflow.id,
            task_id=task_id,
            correlation_id=correlation_id,
            status=outcome,
            input_summary={"stage_key": stage.stage_key, "keys": sorted(input_payload.keys())},
            output_summary=state.output,
            error_message=state.error_message,
            duration_ms=duration_ms,
            started_at=state.started_at or now,
            finished_at=state.completed_at or now,
            logs=[entry.model_dump() for entry in state.logs],
            events=[ev.model_dump() for ev in state.events],
            model_name=state.token_usage.model_name,
            provider=agent.framework,
            prompt_tokens=state.token_usage.prompt_tokens,
            completion_tokens=state.token_usage.completion_tokens,
            total_tokens=state.token_usage.total_tokens,
            cost_usd=cost_attr.cost_usd,
            cost_type=cost_attr.cost_type,
            pricing_source=cost_attr.pricing_source,
            pricing_config=cost_attr.pricing_config,
        )

        if outcome == "failed" and execution.failures:
            stage_keys = [s.stage_key for s in workflow.stages]
            edges = self._extract_edges(workflow)
            graph = self.dep_manager.build_graph(stage_keys, edges)
            stage_statuses = {s.stage_key: s.status for s in workflow.stages}
            stage_names = {s.stage_key: s.name for s in workflow.stages}
            impact = DependencyAnalysisEngine(self.dep_manager).analyze_stage_failure(
                graph,
                stage.stage_key,
                stage_statuses,
                stage_names=stage_names,
                error_message=state.error_message,
            )
            for failure_row in execution.failures:
                failure_row.root_cause = impact.explanation
                failure_row.impacted_agents = impact.all_impacted_stages
                failure_row.recovery_steps = impact.recovery_steps
            self.repo.db.flush()

    def _recompute_workflow_rollup(self, workflow_id: uuid.UUID, *, halted_reason: str | None = None) -> Workflow:
        wf = self._get_workflow_or_404(workflow_id)
        stages = wf.stages
        total_pct = sum(st.progress_percent for st in stages)
        progress_percent = round(total_pct / len(stages)) if stages else 0

        statuses = {st.status for st in stages}
        updates: dict[str, Any] = {"progress_percent": progress_percent}
        if halted_reason == "cancelled":
            updates["status"] = "cancelled"
            updates["completed_at"] = datetime.now(timezone.utc)
        elif halted_reason == "paused":
            updates["status"] = "paused"
        elif "failed" in statuses or halted_reason == "failed":
            updates["status"] = "failed"
        elif stages and all(st.status == "completed" for st in stages):
            updates["status"] = "completed"
            updates["progress_percent"] = 100
            updates["completed_at"] = datetime.now(timezone.utc)
        elif any(st.status == "completed" for st in stages):
            if wf.status not in {"paused", "cancelled", "failed"}:
                updates["status"] = "running"

        return self.repo.update_workflow(wf, **updates)

    async def start_or_resume_workflow(
        self,
        workflow_id: uuid.UUID,
        payload: WorkflowRunRequest | None = None,
        *,
        is_resume: bool = False,
    ) -> WorkflowRunResponse:
        req = payload or WorkflowRunRequest()
        workflow = self._get_workflow_or_404(workflow_id)

        if workflow.status == "completed":
            raise ConflictError(f"Workflow '{workflow_id}' is already completed.")
        if workflow.status == "cancelled":
            raise ConflictError(f"Workflow '{workflow_id}' was cancelled and cannot run.")
        if is_resume and workflow.status not in {"paused", "failed"}:
            raise ConflictError(
                f"Workflow '{workflow_id}' cannot be resumed from status '{workflow.status}'."
            )

        now = datetime.now(timezone.utc)
        if is_resume:
            for st in workflow.stages:
                if st.status in {"failed", "blocked", "stopped"}:
                    self.repo.update_stage(
                        st,
                        status="pending",
                        progress_percent=0,
                        status_summary="Re-queued on workflow resume",
                    )

        workflow = self.repo.update_workflow(
            workflow,
            status="running",
            started_at=workflow.started_at or now,
        )

        stage_map: dict[str, WorkflowStage] = {st.stage_key: st for st in workflow.stages}
        stage_keys = [st.stage_key for st in workflow.stages]
        edges = self._extract_edges(workflow)
        graph = self.dep_manager.build_graph(stage_keys, edges)
        initial_statuses = {st.stage_key: st.status for st in workflow.stages}

        # Pre-resolve adapters before concurrent wave execution
        stage_runtime: dict[str, tuple[Agent, str]] = {}
        for st in workflow.stages:
            if st.status in {"pending", "queued"}:
                stage_runtime[st.stage_key] = self._ensure_stage_adapter_key(st)

        pause_ev, cancel_ev = self._controls.register(workflow.id)
        scheduler = TaskScheduler(self.dep_manager, max_concurrency=req.max_concurrency)

        wave_states: dict[str, tuple[AgentExecutionState, uuid.UUID, str, dict[str, Any]]] = {}

        async def _execute_stage(stage_key: str) -> str:
            st = stage_map[stage_key]
            _, adapter_key = stage_runtime[stage_key]
            override: StageExecutionOverride | None = req.stage_overrides.get(stage_key)
            merged_input = dict(req.input_payload)
            merged_input.setdefault("project_name", workflow.project_name)
            if override and override.input_payload:
                merged_input.update(override.input_payload)

            correlation_id = f"wf-{uuid.uuid4().hex[:12]}"
            task_uuid = uuid.uuid4()
            task_req = AgentTaskRequest(
                task_id=str(task_uuid),
                workflow_id=str(workflow.id),
                title=f"{st.name} ({workflow.project_name})",
                input_payload=merged_input,
                simulate_failure=bool(override.simulate_failure) if override else False,
                failure_reason=override.failure_reason if override else None,
            )
            state = await self.gateway.start_agent(adapter_key, task_req)
            wave_states[stage_key] = (state, task_uuid, correlation_id, merged_input)
            return state.status.value

        async def _on_stages_blocked(blocked_keys: list[str]) -> None:
            for key in blocked_keys:
                st = self.repo.get_stage(workflow.id, key)
                if st is not None:
                    self.repo.update_stage(
                        st,
                        status="blocked",
                        status_summary="Blocked by upstream failure",
                    )

        async def _on_wave_completed(wave_outcomes: dict[str, str]) -> None:
            refreshed_wf = self._get_workflow_or_404(workflow.id)
            refreshed_stages = {s.stage_key: s for s in refreshed_wf.stages}
            for key in wave_outcomes:
                state, task_uuid, correlation_id, merged_input = wave_states.pop(key)
                st = refreshed_stages[key]
                agent, _ = stage_runtime[key]
                task_row = self.repo.create_task(
                    workflow_id=refreshed_wf.id,
                    stage_id=st.id,
                    assigned_agent_id=agent.id,
                    title=f"{st.name} ({refreshed_wf.project_name})",
                    description=f"Stage {st.stage_order}: {st.name}",
                    input_payload=merged_input,
                    status="running",
                    started_at=state.started_at,
                )
                refreshed_wf.tasks.append(task_row)
                self._persist_stage_execution_result(
                    workflow=refreshed_wf,
                    stage=st,
                    agent=agent,
                    task_id=task_row.id,
                    correlation_id=correlation_id,
                    input_payload=merged_input,
                    state=state,
                )
            self._recompute_workflow_rollup(workflow.id)
            if self.ws_manager is not None:
                updated_wf = self._get_workflow_or_404(workflow.id)
                await self.ws_manager.broadcast(
                    "dashboard",
                    "workflow.progress",
                    {
                        "workflow_id": str(updated_wf.id),
                        "project_key": updated_wf.project_key,
                        "status": updated_wf.status,
                        "progress_percent": updated_wf.progress_percent,
                        "completed_stages": [
                            s.stage_key for s in updated_wf.stages if s.status == "completed"
                        ],
                    },
                )
                for key in wave_outcomes:
                    st = next((s for s in updated_wf.stages if s.stage_key == key), None)
                    if st is not None:
                        await self.ws_manager.broadcast(
                            "dashboard",
                            "agent.status_changed",
                            {
                                "workflow_id": str(updated_wf.id),
                                "stage_key": key,
                                "agent_id": str(st.agent_id) if st.agent_id else None,
                                "status": st.status,
                                "progress": st.progress_percent,
                            },
                        )
                        if st.status == "failed":
                            await self.ws_manager.broadcast(
                                "dashboard",
                                "failure.alert",
                                {
                                    "workflow_id": str(updated_wf.id),
                                    "stage_key": key,
                                    "agent_id": str(st.agent_id) if st.agent_id else None,
                                    "message": st.status_summary,
                                    "severity": "high",
                                },
                            )

        try:
            sched_result = await scheduler.schedule(
                graph,
                initial_statuses,
                _execute_stage,
                on_stages_blocked=_on_stages_blocked,
                on_wave_completed=_on_wave_completed,
                pause_event=pause_ev,
                cancel_event=cancel_ev,
            )
        finally:
            self._controls.unregister(workflow.id)

        final_wf = self._recompute_workflow_rollup(
            workflow.id,
            halted_reason=sched_result.halted_reason,
        )
        return WorkflowRunResponse(
            workflow=self._build_detail(final_wf),
            executed_stages=sched_result.executed_stages,
            failed_stages=sched_result.failed_stages,
            blocked_stages=sched_result.blocked_stages,
            parallel_waves=sched_result.parallel_waves,
            halted_reason=sched_result.halted_reason,
        )

    async def run_single_stage(
        self,
        workflow_id: uuid.UUID,
        stage_key: str,
        payload: WorkflowStageRunRequest | None = None,
    ) -> WorkflowRunResponse:
        req = payload or WorkflowStageRunRequest()
        workflow = self._get_workflow_or_404(workflow_id)
        if workflow.status == "cancelled":
            raise ConflictError(f"Workflow '{workflow_id}' is cancelled.")

        stage = self.repo.get_stage(workflow.id, stage_key)
        if stage is None:
            raise NotFoundError(
                f"Stage '{stage_key}' was not found in workflow '{workflow_id}'.",
                details={"workflow_id": str(workflow_id), "stage_key": stage_key},
            )
        if stage.status == "waiting_approval":
            raise ConflictError(
                f"Stage '{stage_key}' requires human approval before proceeding.",
                details={"stage_key": stage_key, "status": stage.status},
            )

        stage_keys = [st.stage_key for st in workflow.stages]
        edges = self._extract_edges(workflow)
        graph = self.dep_manager.build_graph(stage_keys, edges)
        statuses = {st.stage_key: st.status for st in workflow.stages}

        unmet = self.dep_manager.get_unmet_prerequisites(graph, stage_key, statuses)
        if unmet:
            raise ConflictError(
                f"Cannot start stage '{stage_key}' before prerequisite stage(s) complete: {unmet}",
                details={"stage_key": stage_key, "unmet_prerequisites": unmet},
            )

        agent, adapter_key = self._ensure_stage_adapter_key(stage)
        now = datetime.now(timezone.utc)
        workflow = self.repo.update_workflow(
            workflow,
            status="running",
            started_at=workflow.started_at or now,
        )
        merged_input = dict(req.input_payload)
        merged_input.setdefault("project_name", workflow.project_name)

        task_row = self.repo.create_task(
            workflow_id=workflow.id,
            stage_id=stage.id,
            assigned_agent_id=agent.id,
            title=req.title or f"{stage.name} ({workflow.project_name})",
            description=f"Single-stage run for {stage.name}",
            input_payload=merged_input,
            status="running",
            started_at=now,
        )
        workflow.tasks.append(task_row)

        correlation_id = f"stg-{uuid.uuid4().hex[:12]}"
        state = await self.gateway.start_agent(
            adapter_key,
            AgentTaskRequest(
                task_id=str(task_row.id),
                workflow_id=str(workflow.id),
                title=task_row.title,
                input_payload=merged_input,
                simulate_failure=req.simulate_failure,
                failure_reason=req.failure_reason,
            ),
        )

        self._persist_stage_execution_result(
            workflow=workflow,
            stage=stage,
            agent=agent,
            task_id=task_row.id,
            correlation_id=correlation_id,
            input_payload=merged_input,
            state=state,
        )

        refreshed = self._get_workflow_or_404(workflow.id)
        updated_statuses = {st.stage_key: st.status for st in refreshed.stages}
        blocked = sorted(self.dep_manager.compute_blocked_stages(graph, updated_statuses))
        for st in refreshed.stages:
            if st.stage_key in blocked and st.status != "blocked":
                self.repo.update_stage(
                    st,
                    status="blocked",
                    status_summary="Blocked by upstream failure",
                )

        final_wf = self._recompute_workflow_rollup(
            workflow.id,
            halted_reason="failed" if state.status.value == "failed" else None,
        )
        return WorkflowRunResponse(
            workflow=self._build_detail(final_wf),
            executed_stages=[stage_key],
            failed_stages=[stage_key] if state.status.value == "failed" else [],
            blocked_stages=blocked,
            parallel_waves=[[stage_key]],
            halted_reason="failed" if state.status.value == "failed" else None,
        )

    def pause_workflow(self, workflow_id: uuid.UUID) -> WorkflowDetailRead:
        workflow = self._get_workflow_or_404(workflow_id)
        if workflow.status in {"completed", "cancelled"}:
            raise ConflictError(
                f"Workflow '{workflow_id}' cannot be paused from status '{workflow.status}'."
            )
        self._controls.request_pause(workflow.id)
        updated = self.repo.update_workflow(workflow, status="paused")
        return self._build_detail(updated)

    def cancel_workflow(self, workflow_id: uuid.UUID) -> WorkflowDetailRead:
        workflow = self._get_workflow_or_404(workflow_id)
        if workflow.status == "completed":
            raise ConflictError(f"Workflow '{workflow_id}' is already completed and cannot be cancelled.")
        self._controls.request_cancel(workflow.id)
        for st in workflow.stages:
            if st.status not in {"completed", "failed"}:
                self.repo.update_stage(st, status="cancelled", status_summary="Workflow cancelled")
        updated = self.repo.update_workflow(
            workflow,
            status="cancelled",
            completed_at=datetime.now(timezone.utc),
        )
        return self._build_detail(updated)

    def list_tasks(
        self,
        workflow_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
    ) -> TaskListResponse:
        self._get_workflow_or_404(workflow_id)
        items, total = self.repo.list_tasks(
            workflow_id=workflow_id,
            limit=limit,
            offset=offset,
            status=status,
        )
        return TaskListResponse(
            workflow_id=workflow_id,
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    def list_executions(
        self,
        workflow_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
    ) -> WorkflowExecutionHistoryListResponse:
        self._get_workflow_or_404(workflow_id)
        items, total = self.repo.list_executions(
            workflow_id=workflow_id,
            limit=limit,
            offset=offset,
            status=status,
        )
        return WorkflowExecutionHistoryListResponse(
            workflow_id=workflow_id,
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )
