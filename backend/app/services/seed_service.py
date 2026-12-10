"""Idempotent startup demo data seeder aligned with the NEXUS dashboard."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.integrations.agents import AgentFramework
from app.models import (
    AgentEvent,
    AgentExecutionHistory,
    CostRecord,
    FailureRecord,
    HumanApprovalRequest,
    Log,
    Notification,
    Task,
    Workflow,
)
from app.orchestration import DEFAULT_SDLC_DEPENDENCIES, DEFAULT_SDLC_STAGES
from app.repositories.agent_repository import AgentRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.services.agent_gateway import AgentIntegrationGateway
from app.services.agent_service import AdapterFactory

DEMO_PROJECTS = (
    {
        "project_key": "fintech",
        "project_name": "FinTech Core Migration",
        "workflow_name": "FinTech Core Release v3",
        "status": "failed",
        "progress": 48,
        "has_failure": True,
    },
    {
        "project_key": "erp",
        "project_name": "Acme Cloud ERP",
        "workflow_name": "ERP Ledger Sync v2",
        "status": "completed",
        "progress": 100,
        "has_failure": False,
    },
    {
        "project_key": "medsync",
        "project_name": "MedSync HIPAA Portal",
        "workflow_name": "HIPAA Compliance Audit Pipeline",
        "status": "running",
        "progress": 62,
        "has_failure": False,
    },
    {
        "project_key": "retail",
        "project_name": "RetailOS Checkout v3",
        "workflow_name": "Checkout Canary Rollout",
        "status": "completed",
        "progress": 100,
        "has_failure": False,
    },
)


def seed_demo_control_tower_data(
    db: Session,
    gateway: AgentIntegrationGateway,
    adapter_factory: AdapterFactory | None,
) -> bool:
    """Seed illustrative multi-project SDLC workflows when the database has no workflows."""
    existing_wf_count = int(db.scalar(select(func.count(Workflow.id))) or 0)
    if existing_wf_count > 0:
        return False

    agent_repo = AgentRepository(db)
    wf_repo = WorkflowRepository(db)
    now = datetime.now(timezone.utc)

    # Ensure all 10 SDLC agents exist and have runtime adapters bound
    agents_by_slug = {}
    for tpl in DEFAULT_SDLC_STAGES:
        agent = agent_repo.get_by_slug(tpl.stage_key)
        if agent is None:
            agent = agent_repo.create(
                slug=tpl.stage_key,
                name=tpl.name,
                framework=AgentFramework.MOCK.value,
                role=tpl.role,
                description=tpl.description,
                version="1.0.0",
                endpoint_ref=None,
                config_metadata={"seeded_demo": True},
                is_active=True,
                capabilities=[{"capability_name": f"execute_{tpl.role}", "is_enabled": True}],
            )
        if adapter_factory is not None and not gateway.registry.has(agent.slug):
            adapter = adapter_factory(agent)
            if adapter is not None:
                gateway.register_agent(adapter, replace=True)
        agents_by_slug[tpl.stage_key] = agent

    # FinTech stage profile matching tower.html initial operational scenario
    fintech_states = {
        "requirement-analysis": ("completed", 100, "Parsed 42 user stories", 134000),
        "project-planning": ("completed", 100, "Generated 6-sprint DAG", 108000),
        "architecture-design": ("completed", 100, "Approved microservice spec", 185000),
        "ui-ux-design": ("running", 78, "Generating component tokens", 161000),
        "coding": ("failed", 64, "API Integration Failed", 252000),
        "code-review": ("blocked", 0, "Waiting on Coding Agent", None),
        "testing": ("blocked", 0, "Waiting on Code Review", None),
        "security": ("waiting_approval", 40, "Waiting for code scan", 70000),
        "deployment": ("blocked", 0, "Blocked by Coding failure", None),
        "monitoring": ("idle", 0, "Standby for release", None),
    }

    for proj in DEMO_PROJECTS:
        stage_defs = [
            {
                "stage_key": tpl.stage_key,
                "name": tpl.name,
                "stage_order": tpl.stage_order,
                "agent_id": agents_by_slug[tpl.stage_key].id,
                "status_summary": "Pending execution",
            }
            for tpl in DEFAULT_SDLC_STAGES
        ]
        wf = wf_repo.create_workflow(
            project_key=proj["project_key"],
            project_name=proj["project_name"],
            name=proj["workflow_name"],
            description=f"Orchestrated 10-stage SDLC pipeline for {proj['project_name']}",
            stages=stage_defs,
            edges=list(DEFAULT_SDLC_DEPENDENCIES),
            metadata_json={"seeded_demo": True},
        )
        wf_repo.update_workflow(
            wf,
            status=proj["status"],
            progress_percent=proj["progress"],
            started_at=now - timedelta(minutes=30),
            completed_at=now - timedelta(minutes=2) if proj["status"] == "completed" else None,
        )

        if proj["project_key"] == "fintech":
            stages_map = {s.stage_key: s for s in wf.stages}
            for key, (st_status, pct, summary, dur_ms) in fintech_states.items():
                st = stages_map[key]
                wf_repo.update_stage(
                    st,
                    status=st_status,
                    progress_percent=pct,
                    status_summary=summary,
                    started_at=now - timedelta(minutes=20) if pct > 0 else None,
                    completed_at=now - timedelta(minutes=10) if st_status == "completed" else None,
                )
                ag = agents_by_slug[key]
                if key == "coding":
                    agent_repo.update(ag, updates={"status": "failed", "last_heartbeat_at": now})
                elif key == "ui-ux-design":
                    agent_repo.update(ag, updates={"status": "running", "last_heartbeat_at": now})
                elif st_status == "completed":
                    agent_repo.update(ag, updates={"status": "completed", "last_heartbeat_at": now})

                if dur_ms is not None:
                    task = wf_repo.create_task(
                        workflow_id=wf.id,
                        stage_id=st.id,
                        assigned_agent_id=ag.id,
                        title=f"{st.name} ({proj['project_name']})",
                        description=summary,
                        input_payload={"project_key": "fintech"},
                        status="failed" if key == "coding" else st_status,
                    )
                    exec_row = AgentExecutionHistory(
                        agent_id=ag.id,
                        workflow_id=wf.id,
                        task_id=task.id,
                        correlation_id=f"demo-{key}",
                        attempt_number=1,
                        status="failed" if key == "coding" else ("completed" if st_status == "completed" else "started"),
                        duration_ms=dur_ms,
                        started_at=now - timedelta(minutes=15),
                        finished_at=now - timedelta(minutes=10) if st_status in {"completed", "failed"} else None,
                        error_message="Stripe v3 webhook signature verification failed (HTTP 401)" if key == "coding" else None,
                    )
                    db.add(exec_row)
                    db.flush()
                    cost_val = Decimal("0.041200") if key == "coding" else Decimal("0.020500")
                    db.add(
                        CostRecord(
                            workflow_id=wf.id,
                            agent_id=ag.id,
                            task_id=task.id,
                            execution_id=exec_row.id,
                            model_name="nexus-mock-sdlc-v1",
                            provider="mock",
                            cost_type="simulated",
                            pricing_source="simulated_baseline_v1",
                            pricing_config={"mode": "simulated"},
                            prompt_tokens=2400 if key == "coding" else 1400,
                            completion_tokens=1600 if key == "coding" else 900,
                            total_tokens=4000 if key == "coding" else 2300,
                            cost_usd=cost_val,
                            recorded_at=now - timedelta(minutes=10),
                        )
                    )

                    if key == "coding":
                        db.add(
                            FailureRecord(
                                workflow_id=wf.id,
                                agent_id=ag.id,
                                task_id=task.id,
                                execution_id=exec_row.id,
                                severity="high",
                                error_code="HTTP_401",
                                error_message="Error: Stripe v3 webhook signature verification failed (HTTP 401)",
                                stack_trace="POST /v3/webhooks/stripe -> 401 Unauthorized\nReason: Webhook HMAC-SHA256 header mismatch\nImpact: Code Review, Testing, Security, Deployment",
                                root_cause="Coding Agent encountered an API integration error affecting 4 downstream stages.",
                                recovery_steps=[
                                    "Inspect API integration error",
                                    "Correct generated code",
                                    "Retry Coding Agent",
                                    "Validate the output",
                                    "Resume dependent agents after successful completion",
                                ],
                                impacted_agents=["code-review", "testing", "security", "deployment", "monitoring"],
                                is_resolved=False,
                            )
                        )

            # Seed activity logs & events
            for offset_min, lvl, src, msg, ev_type in (
                (18, "INFO", "requirement-analysis", "Requirement Analysis completed", "agent.completed"),
                (15, "INFO", "project-planning", "Project Planning completed", "agent.completed"),
                (11, "INFO", "architecture-design", "Architecture Design completed", "agent.completed"),
                (9, "INFO", "coding", "Coding Agent started", "agent.started"),
                (5, "ERROR", "coding", "Coding Agent encountered an error (HTTP 401)", "agent.failed"),
                (4, "WARNING", "code-review", "Code Review blocked waiting on Coding Agent", "stage.blocked"),
                (3, "INFO", "nexus-ai", "AI recovery suggestion generated", "recovery.suggested"),
            ):
                ts = now - timedelta(minutes=offset_min)
                ag_ref = agents_by_slug.get(src)
                db.add(
                    Log(
                        workflow_id=wf.id,
                        agent_id=ag_ref.id if ag_ref else None,
                        level=lvl,
                        source=src,
                        message=msg,
                        logged_at=ts,
                    )
                )
                db.add(
                    AgentEvent(
                        agent_id=ag_ref.id if ag_ref else None,
                        workflow_id=wf.id,
                        event_type=ev_type,
                        severity="error" if lvl == "ERROR" else ("warning" if lvl == "WARNING" else "info"),
                        payload={"message": msg},
                        occurred_at=ts,
                    )
                )

            # Seed 3 pending human approval gates matching tower.html
            for title, desc, action_type, st_key in (
                ("Coding Agent retry request", "Apply Stripe webhook HMAC patch and re-run build.", "retry_agent", "coding"),
                ("Architecture output approval", "Confirm Redis event-bus topology for FinTech Core.", "approve_architecture", "architecture-design"),
                ("Deployment approval", "Pre-authorize staging canary slot once tests pass.", "authorize_deploy", "deployment"),
            ):
                db.add(
                    HumanApprovalRequest(
                        workflow_id=wf.id,
                        agent_id=agents_by_slug[st_key].id,
                        title=title,
                        description=desc,
                        action_type=action_type,
                        status="pending",
                        proposed_payload={"stage_key": st_key},
                    )
                )

            db.add(
                Notification(
                    workflow_id=wf.id,
                    severity="error",
                    category="failure",
                    title="P1 Failure: Coding Agent",
                    message="Stripe v3 webhook signature mismatch (HTTP 401)",
                    is_read=False,
                )
            )
        else:
            # Mark all stages completed for completed demo projects, partial for running
            for st in wf.stages:
                if proj["status"] == "completed":
                    wf_repo.update_stage(st, status="completed", progress_percent=100, status_summary=f"{st.name} completed")
                elif st.stage_order <= 6:
                    wf_repo.update_stage(st, status="completed", progress_percent=100, status_summary=f"{st.name} completed")
                elif st.stage_order == 7:
                    wf_repo.update_stage(st, status="running", progress_percent=50, status_summary=f"{st.name} running")

    db.flush()
    return True
