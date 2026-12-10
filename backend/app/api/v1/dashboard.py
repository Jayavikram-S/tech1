"""Dashboard overview, projects, settings, and AI telemetry query endpoints."""

from typing import Annotated, Any
import uuid

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.api.v1.costs import get_cost_analytics_service
from app.core.config import get_settings
from app.core.database import get_db
from app.models import (
    Agent,
    AgentEvent,
    FailureRecord,
    HumanApprovalRequest,
    Workflow,
)
from app.monitoring import CostAnalyticsService
from app.repositories.workflow_repository import WorkflowRepository

router = APIRouter(tags=["Dashboard & Settings"])


class ProjectOptionRead(BaseModel):
    """Client project option for the frontend project selector."""

    project_key: str
    project_name: str
    workflow_id: uuid.UUID | None = None
    workflow_status: str
    progress_percent: int


class DashboardOverviewResponse(BaseModel):
    """Unified dashboard payload consumed by tower.html."""

    project_key: str
    project_name: str
    kpis: dict[str, int]
    active_workflow: dict[str, Any] | None = None
    active_failure: dict[str, Any] | None = None
    recent_activities: list[dict[str, Any]] = Field(default_factory=list)
    pending_approvals: list[dict[str, Any]] = Field(default_factory=list)
    cost_summary: dict[str, Any]


class RuntimeSettingsResponse(BaseModel):
    """Non-secret runtime settings exposed to the Control Tower frontend."""

    service: str
    version: str
    environment: str
    demo_mode: bool
    supported_frameworks: list[str]
    human_approval_enforced: bool
    rate_limit_enabled: bool
    heartbeat_stale_seconds: int
    task_timeout_seconds: int


class AiQueryRequest(BaseModel):
    """Question submitted to the NEXUS AI Assistant."""

    project_key: str = Field(default="fintech", max_length=64)
    question: str = Field(..., min_length=1, max_length=1000)


class AiQueryResponse(BaseModel):
    """Telemetry-grounded AI Assistant response."""

    answer: str
    project_key: str
    source: str = "nexus_telemetry"


@router.get(
    "/projects",
    response_model=list[ProjectOptionRead],
    summary="List Client Projects",
)
async def list_projects(db: Session = Depends(get_db)) -> list[ProjectOptionRead]:
    """Return distinct client projects and their latest workflow state."""
    workflows = list(
        db.scalars(select(Workflow).order_by(Workflow.created_at.desc())).all()
    )
    seen: dict[str, ProjectOptionRead] = {}
    for wf in workflows:
        if wf.project_key not in seen:
            seen[wf.project_key] = ProjectOptionRead(
                project_key=wf.project_key,
                project_name=wf.project_name,
                workflow_id=wf.id,
                workflow_status=wf.status,
                progress_percent=wf.progress_percent,
            )
    return list(seen.values())


@router.get(
    "/dashboard/overview",
    response_model=DashboardOverviewResponse,
    summary="Get Unified Control Tower Dashboard Overview",
)
async def get_dashboard_overview(
    project_key: Annotated[str | None, Query()] = None,
    db: Session = Depends(get_db),
    cost_service: CostAnalyticsService = Depends(get_cost_analytics_service),
) -> DashboardOverviewResponse:
    """Return KPIs, 10-stage pipeline, active failure, activity timeline, approvals, and cost summary."""
    wf_repo = WorkflowRepository(db)
    selected_key = project_key or "fintech"
    wf = db.scalar(
        select(Workflow)
        .where(Workflow.project_key == selected_key)
        .order_by(Workflow.created_at.desc())
    )
    if wf is None:
        wf = db.scalar(select(Workflow).order_by(Workflow.created_at.desc()))
        if wf is not None:
            selected_key = wf.project_key

    wf_detail = wf_repo.get_by_id(wf.id) if wf is not None else None

    total_projects = int(
        db.scalar(select(func.count(func.distinct(Workflow.project_key)))) or 0
    )
    active_workflows = int(
        db.scalar(
            select(func.count(Workflow.id)).where(
                Workflow.status.in_(["pending", "running", "paused", "failed"])
            )
        )
        or 0
    )
    total_agents = int(db.scalar(select(func.count(Agent.id))) or 0)

    failure_filters = [FailureRecord.is_resolved.is_(False)]
    if wf_detail is not None:
        failure_filters.append(FailureRecord.workflow_id == wf_detail.id)
    unresolved_failures = list(
        db.scalars(
            select(FailureRecord)
            .where(*failure_filters)
            .order_by(desc(FailureRecord.created_at))
        ).all()
    )
    primary_failure = unresolved_failures[0] if unresolved_failures else None

    pending_approvals_rows = list(
        db.scalars(
            select(HumanApprovalRequest)
            .where(HumanApprovalRequest.status == "pending")
            .order_by(desc(HumanApprovalRequest.created_at))
            .limit(10)
        ).all()
    )
    pending_count = int(
        db.scalar(
            select(func.count(HumanApprovalRequest.id)).where(
                HumanApprovalRequest.status == "pending"
            )
        )
        or 0
    )

    events_stmt = select(AgentEvent).order_by(desc(AgentEvent.occurred_at)).limit(10)
    if wf_detail is not None:
        events_stmt = (
            select(AgentEvent)
            .where(AgentEvent.workflow_id == wf_detail.id)
            .order_by(desc(AgentEvent.occurred_at))
            .limit(10)
        )
    events = list(db.scalars(events_stmt).all())

    cost_summary = cost_service.get_cost_summary(
        workflow_id=wf_detail.id if wf_detail is not None else None
    )

    active_wf_payload = None
    if wf_detail is not None:
        active_wf_payload = {
            "id": str(wf_detail.id),
            "project_key": wf_detail.project_key,
            "project_name": wf_detail.project_name,
            "name": wf_detail.name,
            "status": wf_detail.status,
            "progress_percent": wf_detail.progress_percent,
            "stages": [
                {
                    "id": str(s.id),
                    "stage_key": s.stage_key,
                    "name": s.name,
                    "stage_order": s.stage_order,
                    "status": s.status,
                    "progress_percent": s.progress_percent,
                    "status_summary": s.status_summary,
                    "agent_id": str(s.agent_id) if s.agent_id else None,
                }
                for s in wf_detail.stages
            ],
        }

    active_failure_payload = None
    if primary_failure is not None:
        failed_agent = db.get(Agent, primary_failure.agent_id) if primary_failure.agent_id else None
        active_failure_payload = {
            "id": str(primary_failure.id),
            "agent_name": failed_agent.name if failed_agent else "Coding Agent",
            "severity": primary_failure.severity,
            "error_code": primary_failure.error_code,
            "error_message": primary_failure.error_message,
            "stack_trace": primary_failure.stack_trace,
            "root_cause": primary_failure.root_cause,
            "recovery_steps": primary_failure.recovery_steps,
            "impacted_agents": primary_failure.impacted_agents,
        }

    return DashboardOverviewResponse(
        project_key=selected_key,
        project_name=wf_detail.project_name if wf_detail else "NEXUS Control Tower",
        kpis={
            "total_client_projects": total_projects,
            "active_workflows": active_workflows,
            "total_ai_agents": total_agents,
            "active_failures": len(unresolved_failures),
            "pending_approvals": pending_count,
        },
        active_workflow=active_wf_payload,
        active_failure=active_failure_payload,
        recent_activities=[
            {
                "id": str(e.id),
                "event_type": e.event_type,
                "severity": e.severity,
                "message": (e.payload or {}).get("message") or e.event_type,
                "occurred_at": e.occurred_at.isoformat(),
            }
            for e in reversed(events)
        ],
        pending_approvals=[
            {
                "id": str(a.id),
                "title": a.title,
                "description": a.description,
                "action_type": a.action_type,
                "status": a.status,
                "stage_key": (a.proposed_payload or {}).get("stage_key"),
            }
            for a in pending_approvals_rows
        ],
        cost_summary=cost_summary.model_dump(mode="json"),
    )


@router.get(
    "/settings",
    response_model=RuntimeSettingsResponse,
    summary="Retrieve Non-Secret Application Configuration",
)
async def get_runtime_settings(request: Request) -> RuntimeSettingsResponse:
    """Return safe, non-sensitive backend configuration for the Settings view."""
    settings = getattr(request.app.state, "settings", None) or get_settings()
    return RuntimeSettingsResponse(
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.ENVIRONMENT,
        demo_mode=settings.REGISTER_DEFAULT_MOCK_AGENTS,
        supported_frameworks=["mock", "langchain", "autogen", "crewai"],
        human_approval_enforced=True,
        rate_limit_enabled=settings.RATE_LIMIT_ENABLED,
        heartbeat_stale_seconds=settings.HEARTBEAT_STALE_SECONDS,
        task_timeout_seconds=settings.TASK_TIMEOUT_SECONDS,
    )


@router.post(
    "/ai/query",
    response_model=AiQueryResponse,
    summary="Query NEXUS AI Assistant Telemetry",
)
async def query_ai_assistant(
    payload: AiQueryRequest,
    db: Session = Depends(get_db),
    cost_service: CostAnalyticsService = Depends(get_cost_analytics_service),
) -> AiQueryResponse:
    """Answer operator questions grounded in live workflow, failure, and cost records."""
    q = payload.question.lower()
    wf_repo = WorkflowRepository(db)
    wf = db.scalar(
        select(Workflow)
        .where(Workflow.project_key == payload.project_key)
        .order_by(Workflow.created_at.desc())
    )
    wf_detail = wf_repo.get_by_id(wf.id) if wf is not None else None
    project_name = wf_detail.project_name if wf_detail else payload.project_key

    if any(k in q for k in ("cost", "spend", "token", "expensive")):
        summary = cost_service.get_cost_summary(
            workflow_id=wf_detail.id if wf_detail else None
        )
        if summary.highest_cost_agent:
            top = summary.highest_cost_agent
            return AiQueryResponse(
                project_key=payload.project_key,
                answer=(
                    f"{top.agent_name} accounts for {top.share_percent}% of tracked spend "
                    f"(${top.total_cost_usd} across {top.total_tokens} tokens)."
                ),
            )
        return AiQueryResponse(
            project_key=payload.project_key,
            answer="No token cost records have been recorded for this project yet.",
        )

    if any(k in q for k in ("fail", "error", "why", "resolve", "fix", "affect", "impact")):
        failure = None
        if wf_detail is not None:
            failure = db.scalar(
                select(FailureRecord)
                .where(
                    FailureRecord.workflow_id == wf_detail.id,
                    FailureRecord.is_resolved.is_(False),
                )
                .order_by(desc(FailureRecord.created_at))
            )
        if failure is not None:
            impacted = ", ".join(str(x) for x in (failure.impacted_agents or [])) or "none"
            steps = "; ".join(str(s) for s in (failure.recovery_steps or [])[:3])
            return AiQueryResponse(
                project_key=payload.project_key,
                answer=(
                    f"{failure.error_message}. Downstream impacted stages: {impacted}. "
                    + (f"Recommended recovery: {steps}." if steps else "")
                ),
            )
        return AiQueryResponse(
            project_key=payload.project_key,
            answer=f"{project_name} currently has zero unresolved failures.",
        )

    if wf_detail is not None:
        completed = sum(1 for s in wf_detail.stages if s.status == "completed")
        return AiQueryResponse(
            project_key=payload.project_key,
            answer=(
                f"{project_name} is {wf_detail.progress_percent}% complete "
                f"(status: {wf_detail.status}, {completed}/{len(wf_detail.stages)} stages completed)."
            ),
        )

    return AiQueryResponse(
        project_key=payload.project_key,
        answer="Connected to NEXUS backend telemetry. Create or run a workflow to inspect live progress.",
    )
