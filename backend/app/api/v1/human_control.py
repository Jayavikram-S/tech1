"""Human-in-the-Loop Approval, Control Intervention, Notification, and Audit APIs."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Body, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.v1.workflows import get_workflow_service
from app.core.database import get_db
from app.core.security import APPROVER_ROLES, CONTROL_ROLES, get_current_user, require_roles
from app.models import User
from app.monitoring.cost_calculator import CostCalculatorService
from app.repositories.agent_repository import AgentRepository
from app.repositories.failure_repository import FailureRepository
from app.repositories.governance_repository import GovernanceRepository
from app.repositories.user_repository import UserRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.common import ErrorResponse
from app.schemas.human_control import (
    ApprovalCreateRequest,
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    AuditListResponse,
    ControlReasonRequest,
    HumanApprovalListResponse,
    HumanApprovalRead,
    HumanControlActionResponse,
    NotificationListResponse,
    NotificationRead,
)
from app.services.agent_gateway import AgentIntegrationGateway
from app.services.agent_service import AdapterFactory
from app.services.human_control_service import HumanControlService
from app.services.workflow_service import WorkflowService
from app.websocket.manager import WebSocketConnectionManager

router = APIRouter(tags=["Human Control & Approvals"])

CONTROL_ERROR_RESPONSES = {
    401: {"model": ErrorResponse, "description": "Authentication required"},
    403: {"model": ErrorResponse, "description": "Insufficient role permissions"},
    404: {"model": ErrorResponse, "description": "Target resource not found"},
    409: {"model": ErrorResponse, "description": "Invalid state transition"},
    422: {"model": ErrorResponse, "description": "Validation error"},
}


def get_human_control_service(
    request: Request,
    db: Session = Depends(get_db),
    workflow_service: WorkflowService = Depends(get_workflow_service),
) -> HumanControlService:
    """Resolve HumanControlService wired with repositories, gateway, and WebSocket manager."""
    settings = getattr(request.app.state, "settings", None)
    gateway: AgentIntegrationGateway = request.app.state.agent_gateway
    adapter_factory: AdapterFactory | None = getattr(request.app.state, "mock_adapter_factory", None)
    ws_manager: WebSocketConnectionManager | None = getattr(request.app.state, "ws_manager", None)
    pricing_cfg = settings.PROVIDER_PRICING_CONFIG if settings is not None else {}
    return HumanControlService(
        governance_repo=GovernanceRepository(db),
        user_repo=UserRepository(db),
        agent_repo=AgentRepository(db),
        workflow_repo=WorkflowRepository(db),
        failure_repo=FailureRepository(db),
        workflow_service=workflow_service,
        gateway=gateway,
        adapter_factory=adapter_factory,
        ws_manager=ws_manager,
        cost_calculator=CostCalculatorService(pricing_cfg),
    )


@router.post(
    "/control/agents/{agent_id}/pause",
    response_model=HumanControlActionResponse,
    summary="Pause an Agent",
    responses=CONTROL_ERROR_RESPONSES,
)
async def pause_agent(
    agent_id: str,
    payload: ControlReasonRequest,
    actor: User = Depends(require_roles(*CONTROL_ROLES)),
    service: HumanControlService = Depends(get_human_control_service),
) -> HumanControlActionResponse:
    """Pause an agent (requires operator, delivery_lead, or admin role)."""
    return await service.pause_agent(agent_id, actor=actor, reason=payload.reason)


@router.post(
    "/control/agents/{agent_id}/resume",
    response_model=HumanControlActionResponse,
    summary="Resume a Paused Agent",
    responses=CONTROL_ERROR_RESPONSES,
)
async def resume_agent(
    agent_id: str,
    payload: ControlReasonRequest,
    actor: User = Depends(require_roles(*CONTROL_ROLES)),
    service: HumanControlService = Depends(get_human_control_service),
) -> HumanControlActionResponse:
    """Resume a paused agent."""
    return await service.resume_agent(agent_id, actor=actor, reason=payload.reason)


@router.post(
    "/control/agents/{agent_id}/stop",
    response_model=HumanControlActionResponse,
    summary="Stop an Agent",
    responses=CONTROL_ERROR_RESPONSES,
)
async def stop_agent(
    agent_id: str,
    payload: ControlReasonRequest,
    actor: User = Depends(require_roles(*CONTROL_ROLES)),
    service: HumanControlService = Depends(get_human_control_service),
) -> HumanControlActionResponse:
    """Stop an agent immediately."""
    return await service.stop_agent(agent_id, actor=actor, reason=payload.reason)


@router.post(
    "/control/tasks/{task_id}/retry",
    response_model=HumanControlActionResponse,
    summary="Retry a Failed Task",
    responses=CONTROL_ERROR_RESPONSES,
)
async def retry_task(
    task_id: uuid.UUID,
    payload: ControlReasonRequest,
    actor: User = Depends(require_roles(*CONTROL_ROLES)),
    service: HumanControlService = Depends(get_human_control_service),
) -> HumanControlActionResponse:
    """Retry a failed task and update workflow/stage/execution records."""
    return await service.retry_failed_task(task_id, actor=actor, reason=payload.reason)


@router.post(
    "/control/workflows/{workflow_id}/cancel",
    response_model=HumanControlActionResponse,
    summary="Cancel a Workflow",
    responses=CONTROL_ERROR_RESPONSES,
)
async def cancel_workflow(
    workflow_id: uuid.UUID,
    payload: ControlReasonRequest,
    actor: User = Depends(require_roles(*CONTROL_ROLES)),
    service: HumanControlService = Depends(get_human_control_service),
) -> HumanControlActionResponse:
    """Cancel an active or pending workflow with audit logging."""
    return await service.cancel_workflow(workflow_id, actor=actor, reason=payload.reason)


@router.get(
    "/control/audit",
    response_model=AuditListResponse,
    summary="Retrieve Human Control & Approval Audit History",
    responses={401: CONTROL_ERROR_RESPONSES[401]},
)
async def list_audit_history(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    workflow_id: Annotated[uuid.UUID | None, Query()] = None,
    agent_id: Annotated[uuid.UUID | None, Query()] = None,
    _current_user: User = Depends(get_current_user),
    service: HumanControlService = Depends(get_human_control_service),
) -> AuditListResponse:
    """List recorded human control interventions and approval decisions."""
    return service.list_audit_history(
        limit=limit,
        offset=offset,
        workflow_id=workflow_id,
        agent_id=agent_id,
    )


@router.post(
    "/approvals",
    response_model=HumanApprovalRead,
    status_code=status.HTTP_201_CREATED,
    summary="Submit Human Approval Request",
    description="Create a pending human-in-the-loop approval gate, lock associated task/stage, and alert authorized approvers.",
    responses=CONTROL_ERROR_RESPONSES,
)
async def create_approval_request(
    payload: ApprovalCreateRequest,
    requester: User = Depends(require_roles(*CONTROL_ROLES)),
    service: HumanControlService = Depends(get_human_control_service),
) -> HumanApprovalRead:
    """Submit a new human approval request."""
    return await service.create_approval_request(payload, requester=requester)


@router.get(
    "/approvals",
    response_model=HumanApprovalListResponse,
    summary="List Human Approval Requests",
    responses={401: CONTROL_ERROR_RESPONSES[401]},
)
async def list_approvals(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    workflow_id: Annotated[uuid.UUID | None, Query()] = None,
    agent_id: Annotated[uuid.UUID | None, Query()] = None,
    _current_user: User = Depends(get_current_user),
    service: HumanControlService = Depends(get_human_control_service),
) -> HumanApprovalListResponse:
    """List approval requests with pending count."""
    return service.list_approvals(
        limit=limit,
        offset=offset,
        status=status_filter,
        workflow_id=workflow_id,
        agent_id=agent_id,
    )


@router.get(
    "/approvals/{approval_id}",
    response_model=HumanApprovalRead,
    summary="Retrieve Approval Request Details",
    responses={401: CONTROL_ERROR_RESPONSES[401], 404: CONTROL_ERROR_RESPONSES[404]},
)
async def get_approval(
    approval_id: uuid.UUID,
    _current_user: User = Depends(get_current_user),
    service: HumanControlService = Depends(get_human_control_service),
) -> HumanApprovalRead:
    """Get a single approval request."""
    return service.get_approval(approval_id)


@router.post(
    "/approvals/{approval_id}/approve",
    response_model=ApprovalDecisionResponse,
    summary="Approve Pending Request or Critical Transition",
    description="Requires `admin` or `delivery_lead` role. Records decision and allows agent/workflow to proceed.",
    responses=CONTROL_ERROR_RESPONSES,
)
async def approve_request(
    approval_id: uuid.UUID,
    payload: ApprovalDecisionRequest,
    reviewer: User = Depends(require_roles(*APPROVER_ROLES)),
    service: HumanControlService = Depends(get_human_control_service),
) -> ApprovalDecisionResponse:
    """Approve a pending approval request."""
    return await service.decide_approval(
        approval_id,
        decision="approved",
        payload=payload,
        reviewer=reviewer,
    )


@router.post(
    "/approvals/{approval_id}/reject",
    response_model=ApprovalDecisionResponse,
    summary="Reject Pending Request or Critical Transition",
    description="Requires `admin` or `delivery_lead` role. Records rejection and blocks associated task or stage.",
    responses=CONTROL_ERROR_RESPONSES,
)
async def reject_request(
    approval_id: uuid.UUID,
    payload: ApprovalDecisionRequest,
    reviewer: User = Depends(require_roles(*APPROVER_ROLES)),
    service: HumanControlService = Depends(get_human_control_service),
) -> ApprovalDecisionResponse:
    """Reject a pending approval request."""
    return await service.decide_approval(
        approval_id,
        decision="rejected",
        payload=payload,
        reviewer=reviewer,
    )


@router.get(
    "/notifications",
    response_model=NotificationListResponse,
    summary="List Operator Notifications",
    responses={401: CONTROL_ERROR_RESPONSES[401]},
)
async def list_notifications(
    unread_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    current_user: User = Depends(get_current_user),
    service: HumanControlService = Depends(get_human_control_service),
) -> NotificationListResponse:
    """List alerts and notifications for the authenticated user."""
    return service.list_notifications(
        user=current_user,
        unread_only=unread_only,
        limit=limit,
        offset=offset,
    )


@router.patch(
    "/notifications/{notification_id}/read",
    response_model=NotificationRead,
    summary="Mark Notification as Read",
    responses={401: CONTROL_ERROR_RESPONSES[401], 404: CONTROL_ERROR_RESPONSES[404]},
)
async def mark_notification_read(
    notification_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: HumanControlService = Depends(get_human_control_service),
) -> NotificationRead:
    """Mark a notification as read."""
    return service.mark_notification_read(notification_id, user=current_user)
