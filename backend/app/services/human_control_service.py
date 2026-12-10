"""Human-in-the-Loop approval, control intervention, notification, and audit service."""

from datetime import datetime, timezone
from typing import Any
import uuid

from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.core.security import APPROVER_ROLES
from app.integrations.agents import AgentTaskRequest
from app.models import HumanApprovalRequest, Notification, Task, User
from app.monitoring.cost_calculator import CostCalculatorService
from app.repositories.agent_repository import AgentRepository
from app.repositories.failure_repository import FailureRepository
from app.repositories.governance_repository import GovernanceRepository
from app.repositories.user_repository import UserRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.human_control import (
    ApprovalCreateRequest,
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    AuditListResponse,
    AuditRecordRead,
    HumanApprovalListResponse,
    HumanApprovalRead,
    HumanControlActionResponse,
    NotificationListResponse,
)
from app.services.agent_gateway import AgentIntegrationGateway
from app.services.agent_service import AdapterFactory
from app.services.workflow_service import WorkflowService
from app.websocket.manager import WebSocketConnectionManager

logger = get_logger("nexus.human_control")


class HumanControlService:
    """Coordinates authorized human supervision, approval gates, retries, and audit logs."""

    def __init__(
        self,
        governance_repo: GovernanceRepository,
        user_repo: UserRepository,
        agent_repo: AgentRepository,
        workflow_repo: WorkflowRepository,
        failure_repo: FailureRepository,
        workflow_service: WorkflowService,
        gateway: AgentIntegrationGateway,
        *,
        adapter_factory: AdapterFactory | None = None,
        ws_manager: WebSocketConnectionManager | None = None,
        cost_calculator: CostCalculatorService | None = None,
    ) -> None:
        self.repo = governance_repo
        self.user_repo = user_repo
        self.agent_repo = agent_repo
        self.workflow_repo = workflow_repo
        self.failure_repo = failure_repo
        self.workflow_service = workflow_service
        self.gateway = gateway
        self._adapter_factory = adapter_factory
        self.ws_manager = ws_manager
        self.cost_calculator = cost_calculator or CostCalculatorService()

    async def _broadcast(self, event_type: str, data: dict[str, Any]) -> None:
        if self.ws_manager is not None:
            await self.ws_manager.broadcast("dashboard", event_type, data)

    def _get_agent_or_404(self, identifier: str):
        agent = self.agent_repo.get_by_identifier(identifier)
        if agent is None:
            raise NotFoundError(
                f"Agent '{identifier}' was not found.",
                details={"agent_id": identifier},
            )
        return agent

    async def pause_agent(
        self,
        identifier: str,
        *,
        actor: User,
        reason: str,
    ) -> HumanControlActionResponse:
        agent = self._get_agent_or_404(identifier)
        if not agent.is_active:
            raise ConflictError(f"Agent '{agent.slug}' is deactivated.")

        if self.gateway.registry.has(agent.slug):
            await self.gateway.stop_agent(agent.slug, reason=f"Paused by {actor.username}: {reason}")

        now = datetime.now(timezone.utc)
        self.agent_repo.update(agent, updates={"status": "paused", "last_heartbeat_at": now})
        self.repo.record_audit_entry(
            event_type="control.agent_paused",
            severity="warning",
            actor_id=actor.id,
            actor_username=actor.username,
            actor_role=actor.role,
            action="pause_agent",
            target_type="agent",
            target_id=str(agent.id),
            reason=reason,
            agent_id=agent.id,
            extra={"slug": agent.slug},
        )
        await self._broadcast(
            "agent.status_changed",
            {"agent_id": str(agent.id), "slug": agent.slug, "status": "paused", "actor": actor.username},
        )
        await self._broadcast(
            "control.action",
            {"action": "pause_agent", "agent_id": str(agent.id), "actor": actor.username, "reason": reason},
        )
        return HumanControlActionResponse(
            action="pause_agent",
            target_type="agent",
            target_id=agent.id,
            status="paused",
            performed_by_id=actor.id,
            performed_by_username=actor.username,
            performed_by_role=actor.role,
            reason=reason,
            timestamp=now,
            details={"slug": agent.slug},
        )

    async def resume_agent(
        self,
        identifier: str,
        *,
        actor: User,
        reason: str,
    ) -> HumanControlActionResponse:
        agent = self._get_agent_or_404(identifier)
        if not agent.is_active:
            raise ConflictError(f"Agent '{agent.slug}' is deactivated and cannot resume.")

        now = datetime.now(timezone.utc)
        new_status = "idle"
        self.agent_repo.update(agent, updates={"status": new_status, "last_heartbeat_at": now})
        self.repo.record_audit_entry(
            event_type="control.agent_resumed",
            severity="info",
            actor_id=actor.id,
            actor_username=actor.username,
            actor_role=actor.role,
            action="resume_agent",
            target_type="agent",
            target_id=str(agent.id),
            reason=reason,
            agent_id=agent.id,
            extra={"slug": agent.slug},
        )
        await self._broadcast(
            "agent.status_changed",
            {"agent_id": str(agent.id), "slug": agent.slug, "status": new_status, "actor": actor.username},
        )
        await self._broadcast(
            "control.action",
            {"action": "resume_agent", "agent_id": str(agent.id), "actor": actor.username, "reason": reason},
        )
        return HumanControlActionResponse(
            action="resume_agent",
            target_type="agent",
            target_id=agent.id,
            status=new_status,
            performed_by_id=actor.id,
            performed_by_username=actor.username,
            performed_by_role=actor.role,
            reason=reason,
            timestamp=now,
            details={"slug": agent.slug},
        )

    async def stop_agent(
        self,
        identifier: str,
        *,
        actor: User,
        reason: str,
    ) -> HumanControlActionResponse:
        agent = self._get_agent_or_404(identifier)
        if self.gateway.registry.has(agent.slug):
            await self.gateway.stop_agent(agent.slug, reason=f"Stopped by {actor.username}: {reason}")

        now = datetime.now(timezone.utc)
        self.agent_repo.update(agent, updates={"status": "stopped", "last_heartbeat_at": now})
        self.repo.record_audit_entry(
            event_type="control.agent_stopped",
            severity="warning",
            actor_id=actor.id,
            actor_username=actor.username,
            actor_role=actor.role,
            action="stop_agent",
            target_type="agent",
            target_id=str(agent.id),
            reason=reason,
            agent_id=agent.id,
            extra={"slug": agent.slug},
        )
        await self._broadcast(
            "agent.status_changed",
            {"agent_id": str(agent.id), "slug": agent.slug, "status": "stopped", "actor": actor.username},
        )
        await self._broadcast(
            "control.action",
            {"action": "stop_agent", "agent_id": str(agent.id), "actor": actor.username, "reason": reason},
        )
        return HumanControlActionResponse(
            action="stop_agent",
            target_type="agent",
            target_id=agent.id,
            status="stopped",
            performed_by_id=actor.id,
            performed_by_username=actor.username,
            performed_by_role=actor.role,
            reason=reason,
            timestamp=now,
            details={"slug": agent.slug},
        )

    async def _execute_task_with_adapter(self, task: Task) -> str:
        if task.assigned_agent_id is None:
            raise ConflictError(f"Task '{task.id}' has no assigned agent.")
        agent = self.agent_repo.get_by_id(task.assigned_agent_id)
        if agent is None or not agent.is_active:
            raise ConflictError("Assigned agent is missing or deactivated.")

        adapter_key: str | None = None
        if self.gateway.registry.has(agent.slug):
            adapter_key = agent.slug
        elif self._adapter_factory is not None:
            adapter = self._adapter_factory(agent)
            if adapter is not None:
                self.gateway.register_agent(adapter, replace=True)
                adapter_key = adapter.get_registration().slug

        if adapter_key is None:
            raise ConflictError(f"No runtime adapter attached for agent '{agent.slug}'.")

        correlation_id = f"retry-{uuid.uuid4().hex[:12]}"
        state = await self.gateway.start_agent(
            adapter_key,
            AgentTaskRequest(
                task_id=str(task.id),
                workflow_id=str(task.workflow_id),
                title=task.title,
                input_payload=dict(task.input_payload or {}),
            ),
        )
        now = datetime.now(timezone.utc)
        outcome = state.status.value
        task.status = outcome
        task.output_payload = state.output
        task.completed_at = state.completed_at or now
        self.agent_repo.update(agent, updates={"status": outcome, "last_heartbeat_at": now})

        cost_attr = self.cost_calculator.resolve_execution_cost(provider=agent.framework, state=state)
        duration_ms = int(round(state.execution_time * 1000)) if state.execution_time is not None else None
        self.agent_repo.record_execution(
            agent=agent,
            workflow_id=task.workflow_id,
            task_id=task.id,
            correlation_id=correlation_id,
            status=outcome,
            input_summary={"task_id": str(task.id), "retry": task.retry_count},
            output_summary=state.output,
            error_message=state.error_message,
            duration_ms=duration_ms,
            started_at=state.started_at or now,
            finished_at=state.completed_at or now,
            logs=[e.model_dump() for e in state.logs],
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

        if task.stage_id is not None:
            wf = self.workflow_repo.get_by_id(task.workflow_id)
            if wf is not None:
                stage = next((s for s in wf.stages if s.id == task.stage_id), None)
                if stage is not None:
                    self.workflow_repo.update_stage(
                        stage,
                        status=outcome,
                        progress_percent=100 if outcome == "completed" else state.progress,
                        status_summary=(
                            str((state.output or {}).get("summary") or f"{stage.name} completed")
                            if outcome == "completed"
                            else (state.error_message or f"{stage.name} {outcome}")
                        )[:255],
                        completed_at=state.completed_at or now,
                    )
                    if outcome == "completed":
                        # Unblock downstream stages that were blocked by this stage's prior failure
                        for s in wf.stages:
                            if s.status == "blocked":
                                self.workflow_repo.update_stage(
                                    s,
                                    status="pending",
                                    status_summary="Unblocked after upstream retry succeeded",
                                )
                self.workflow_service._recompute_workflow_rollup(wf.id)
        return outcome

    async def retry_failed_task(
        self,
        task_id: uuid.UUID,
        *,
        actor: User,
        reason: str,
    ) -> HumanControlActionResponse:
        task = self.repo.get_task_by_id(task_id)
        if task is None:
            raise NotFoundError(f"Task '{task_id}' was not found.", details={"task_id": str(task_id)})
        if task.status != "failed":
            raise ConflictError(
                f"Only failed tasks can be retried (current status: '{task.status}').",
                details={"task_id": str(task_id), "status": task.status},
            )
        if task.retry_count >= task.max_retries:
            raise ConflictError(
                f"Task '{task_id}' has reached max_retries ({task.max_retries}).",
                details={"retry_count": task.retry_count, "max_retries": task.max_retries},
            )

        task.retry_count += 1
        task.status = "running"
        task.started_at = datetime.now(timezone.utc)
        outcome = await self._execute_task_with_adapter(task)

        now = datetime.now(timezone.utc)
        self.repo.record_audit_entry(
            event_type="control.task_retried",
            severity="info" if outcome == "completed" else "warning",
            actor_id=actor.id,
            actor_username=actor.username,
            actor_role=actor.role,
            action="retry_task",
            target_type="task",
            target_id=str(task.id),
            reason=reason,
            agent_id=task.assigned_agent_id,
            workflow_id=task.workflow_id,
            task_id=task.id,
            extra={"retry_count": task.retry_count, "outcome": outcome},
        )
        await self._broadcast(
            "control.action",
            {
                "action": "retry_task",
                "task_id": str(task.id),
                "workflow_id": str(task.workflow_id),
                "status": outcome,
                "actor": actor.username,
            },
        )
        return HumanControlActionResponse(
            action="retry_task",
            target_type="task",
            target_id=task.id,
            status=outcome,
            performed_by_id=actor.id,
            performed_by_username=actor.username,
            performed_by_role=actor.role,
            reason=reason,
            timestamp=now,
            details={"retry_count": task.retry_count, "workflow_id": str(task.workflow_id)},
        )

    async def cancel_workflow(
        self,
        workflow_id: uuid.UUID,
        *,
        actor: User,
        reason: str,
    ) -> HumanControlActionResponse:
        detail = self.workflow_service.cancel_workflow(workflow_id)
        now = datetime.now(timezone.utc)
        self.repo.record_audit_entry(
            event_type="control.workflow_cancelled",
            severity="warning",
            actor_id=actor.id,
            actor_username=actor.username,
            actor_role=actor.role,
            action="cancel_workflow",
            target_type="workflow",
            target_id=str(workflow_id),
            reason=reason,
            workflow_id=workflow_id,
        )
        await self._broadcast(
            "workflow.progress",
            {
                "workflow_id": str(workflow_id),
                "status": detail.status,
                "progress_percent": detail.progress_percent,
                "actor": actor.username,
            },
        )
        await self._broadcast(
            "control.action",
            {
                "action": "cancel_workflow",
                "workflow_id": str(workflow_id),
                "actor": actor.username,
                "reason": reason,
            },
        )
        return HumanControlActionResponse(
            action="cancel_workflow",
            target_type="workflow",
            target_id=workflow_id,
            status=detail.status,
            performed_by_id=actor.id,
            performed_by_username=actor.username,
            performed_by_role=actor.role,
            reason=reason,
            timestamp=now,
            details={"project_key": detail.project_key},
        )

    async def create_approval_request(
        self,
        payload: ApprovalCreateRequest,
        *,
        requester: User,
    ) -> HumanApprovalRequest:
        if payload.workflow_id is not None and self.workflow_repo.get_by_id(payload.workflow_id) is None:
            raise NotFoundError(f"Workflow '{payload.workflow_id}' was not found.")
        if payload.agent_id is not None and self.agent_repo.get_by_id(payload.agent_id) is None:
            raise NotFoundError(f"Agent '{payload.agent_id}' was not found.")
        task: Task | None = None
        if payload.task_id is not None:
            task = self.repo.get_task_by_id(payload.task_id)
            if task is None:
                raise NotFoundError(f"Task '{payload.task_id}' was not found.")
            task.status = "waiting_approval"

        proposed = dict(payload.proposed_payload)
        if payload.stage_key:
            proposed["stage_key"] = payload.stage_key

        if payload.workflow_id is not None and payload.stage_key:
            stage = self.workflow_repo.get_stage(payload.workflow_id, payload.stage_key)
            if stage is None:
                raise NotFoundError(
                    f"Stage '{payload.stage_key}' was not found in workflow '{payload.workflow_id}'."
                )
            self.workflow_repo.update_stage(
                stage,
                status="waiting_approval",
                status_summary=f"Awaiting approval: {payload.title}"[:255],
            )

        # Never auto-approve: always persisted as pending
        approval = self.repo.create_approval(
            workflow_id=payload.workflow_id,
            agent_id=payload.agent_id,
            task_id=payload.task_id,
            requested_by_id=requester.id,
            title=payload.title,
            description=payload.description,
            action_type=payload.action_type,
            proposed_payload=proposed,
        )

        # Alert authorized approvers (admin & delivery_lead)
        approvers = self.user_repo.list_by_roles(set(APPROVER_ROLES))
        self.repo.create_notifications(
            user_ids=[u.id for u in approvers],
            workflow_id=payload.workflow_id,
            severity="warning",
            category="approval",
            title=f"Approval Required: {payload.title}",
            message=payload.description,
            metadata_json={"approval_id": str(approval.id), "action_type": payload.action_type},
        )

        self.repo.record_audit_entry(
            event_type="approval.requested",
            severity="warning",
            actor_id=requester.id,
            actor_username=requester.username,
            actor_role=requester.role,
            action="request_approval",
            target_type="approval",
            target_id=str(approval.id),
            reason=payload.description,
            agent_id=payload.agent_id,
            workflow_id=payload.workflow_id,
            task_id=payload.task_id,
            decision="pending",
        )

        await self._broadcast(
            "approval.requested",
            {
                "approval_id": str(approval.id),
                "title": approval.title,
                "action_type": approval.action_type,
                "status": "pending",
                "workflow_id": str(approval.workflow_id) if approval.workflow_id else None,
                "agent_id": str(approval.agent_id) if approval.agent_id else None,
                "requested_by": requester.username,
            },
        )
        return approval

    async def decide_approval(
        self,
        approval_id: uuid.UUID,
        *,
        decision: str,
        payload: ApprovalDecisionRequest,
        reviewer: User,
    ) -> ApprovalDecisionResponse:
        approval = self.repo.get_approval_by_id(approval_id)
        if approval is None:
            raise NotFoundError(f"Approval request '{approval_id}' was not found.")
        if approval.status != "pending":
            raise ConflictError(
                f"Approval request '{approval_id}' is already '{approval.status}'.",
                details={"status": approval.status},
            )

        updated = self.repo.record_approval_decision(
            approval,
            reviewed_by_id=reviewer.id,
            status=decision,
            decision_notes=payload.decision_notes,
        )

        executed_action: str | None = None
        downstream_status: str | None = None
        stage_key = (updated.proposed_payload or {}).get("stage_key")

        if decision == "approved":
            if updated.task_id is not None:
                task = self.repo.get_task_by_id(updated.task_id)
                if task is not None:
                    if payload.execute_on_approve and task.assigned_agent_id is not None:
                        task.status = "running"
                        downstream_status = await self._execute_task_with_adapter(task)
                        executed_action = "task_executed"
                    else:
                        task.status = "queued"
                        downstream_status = "queued"
                        executed_action = "task_approved"
            if updated.workflow_id is not None and stage_key:
                stage = self.workflow_repo.get_stage(updated.workflow_id, str(stage_key))
                if stage is not None and stage.status == "waiting_approval":
                    self.workflow_repo.update_stage(
                        stage,
                        status="pending",
                        status_summary=f"Approved by {reviewer.username}",
                    )
                    if payload.execute_on_approve and updated.task_id is None:
                        run_res = await self.workflow_service.run_single_stage(
                            updated.workflow_id,
                            str(stage_key),
                        )
                        downstream_status = run_res.workflow.status
                        executed_action = "stage_executed"
                    elif downstream_status is None:
                        downstream_status = "pending"
                        executed_action = "transition_approved"
        else:
            # Rejected: block task / stage from proceeding
            if updated.task_id is not None:
                task = self.repo.get_task_by_id(updated.task_id)
                if task is not None:
                    task.status = "cancelled"
                    downstream_status = "cancelled"
                    executed_action = "task_rejected"
            if updated.workflow_id is not None and stage_key:
                stage = self.workflow_repo.get_stage(updated.workflow_id, str(stage_key))
                if stage is not None:
                    self.workflow_repo.update_stage(
                        stage,
                        status="blocked",
                        status_summary=f"Rejected by {reviewer.username}: {payload.decision_notes}"[:255],
                    )
                    downstream_status = "blocked"
                    executed_action = "transition_rejected"

        if updated.requested_by_id is not None:
            self.repo.create_notifications(
                user_ids=[updated.requested_by_id],
                workflow_id=updated.workflow_id,
                severity="info" if decision == "approved" else "warning",
                category="approval",
                title=f"Approval {decision.title()}: {updated.title}",
                message=payload.decision_notes,
                metadata_json={"approval_id": str(updated.id), "decision": decision},
            )

        self.repo.record_audit_entry(
            event_type=f"approval.{decision}",
            severity="info" if decision == "approved" else "warning",
            actor_id=reviewer.id,
            actor_username=reviewer.username,
            actor_role=reviewer.role,
            action=f"{decision}_approval",
            target_type="approval",
            target_id=str(updated.id),
            reason=payload.decision_notes,
            agent_id=updated.agent_id,
            workflow_id=updated.workflow_id,
            task_id=updated.task_id,
            decision=decision,
            extra={"executed_action": executed_action, "downstream_status": downstream_status},
        )

        await self._broadcast(
            "approval.decided",
            {
                "approval_id": str(updated.id),
                "title": updated.title,
                "decision": decision,
                "reviewed_by": reviewer.username,
                "decision_notes": payload.decision_notes,
                "executed_action": executed_action,
                "downstream_status": downstream_status,
            },
        )
        return ApprovalDecisionResponse(
            approval=HumanApprovalRead.model_validate(updated),
            executed_action=executed_action,
            downstream_status=downstream_status,
        )

    def list_approvals(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        workflow_id: uuid.UUID | None = None,
        agent_id: uuid.UUID | None = None,
    ) -> HumanApprovalListResponse:
        items, total, pending_count = self.repo.list_approvals(
            limit=limit,
            offset=offset,
            status=status,
            workflow_id=workflow_id,
            agent_id=agent_id,
        )
        return HumanApprovalListResponse(
            items=items,
            total=total,
            pending_count=pending_count,
            limit=limit,
            offset=offset,
        )

    def get_approval(self, approval_id: uuid.UUID) -> HumanApprovalRequest:
        approval = self.repo.get_approval_by_id(approval_id)
        if approval is None:
            raise NotFoundError(f"Approval request '{approval_id}' was not found.")
        return approval

    def list_audit_history(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        workflow_id: uuid.UUID | None = None,
        agent_id: uuid.UUID | None = None,
    ) -> AuditListResponse:
        events, total = self.repo.list_audit_events(
            limit=limit,
            offset=offset,
            workflow_id=workflow_id,
            agent_id=agent_id,
        )
        items = [
            AuditRecordRead(
                id=ev.id,
                event_type=ev.event_type,
                actor_id=(ev.payload or {}).get("actor_id"),
                actor_username=(ev.payload or {}).get("actor_username"),
                actor_role=(ev.payload or {}).get("actor_role"),
                action=str((ev.payload or {}).get("action") or ev.event_type),
                target_type=(ev.payload or {}).get("target_type"),
                target_id=(ev.payload or {}).get("target_id"),
                decision=(ev.payload or {}).get("decision"),
                reason=(ev.payload or {}).get("reason"),
                agent_id=ev.agent_id,
                workflow_id=ev.workflow_id,
                occurred_at=ev.occurred_at,
                payload=ev.payload or {},
            )
            for ev in events
        ]
        return AuditListResponse(items=items, total=total, limit=limit, offset=offset)

    def list_notifications(
        self,
        *,
        user: User,
        unread_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> NotificationListResponse:
        items, total, unread_count = self.repo.list_notifications(
            user_id=user.id,
            unread_only=unread_only,
            limit=limit,
            offset=offset,
        )
        return NotificationListResponse(
            items=items,
            total=total,
            unread_count=unread_count,
            limit=limit,
            offset=offset,
        )

    def mark_notification_read(self, notification_id: uuid.UUID, *, user: User) -> Notification:
        notif = self.repo.get_notification_by_id(notification_id)
        if notif is None or (notif.user_id is not None and notif.user_id != user.id):
            raise NotFoundError(f"Notification '{notification_id}' was not found.")
        return self.repo.mark_notification_read(notif)
