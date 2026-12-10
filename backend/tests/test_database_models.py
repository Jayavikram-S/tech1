"""Phase 2 tests for Alembic migrations, database connectivity, and CRUD across all 14 models."""

from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from app.core.database import (
    clear_database_caches,
    mask_database_url,
    session_scope,
    validate_database_connection,
)
from app.models import (
    Agent,
    AgentCapability,
    AgentDependency,
    AgentEvent,
    AgentExecutionHistory,
    CostRecord,
    FailureRecord,
    HumanApprovalRequest,
    Log,
    Notification,
    Task,
    User,
    Workflow,
    WorkflowStage,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]

EXPECTED_TABLES = {
    "users",
    "agents",
    "agent_capabilities",
    "workflows",
    "workflow_stages",
    "tasks",
    "agent_execution_history",
    "logs",
    "agent_events",
    "failure_records",
    "agent_dependencies",
    "cost_records",
    "human_approval_requests",
    "notifications",
}


def _run_alembic_upgrade(db_url: str) -> None:
    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")


def _run_alembic_downgrade(db_url: str) -> None:
    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.downgrade(alembic_cfg, "base")


def test_mask_database_url_hides_password() -> None:
    masked = mask_database_url("postgresql+psycopg2://postgres:supersecret@localhost:5432/nexus")
    assert "supersecret" not in masked
    assert "postgres:***@localhost:5432/nexus" in masked
    assert mask_database_url("") == "<unconfigured>"


def test_database_connectivity_validation(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'connect.db').as_posix()}"
    try:
        ok, err = validate_database_connection(database_url=db_url)
        assert ok is True
        assert err is None

        bad_ok, bad_err = validate_database_connection(database_url="")
        assert bad_ok is False
        assert bad_err is not None
    finally:
        clear_database_caches()


def test_alembic_migration_creates_and_drops_all_14_tables(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'alembic_test.db').as_posix()}"
    try:
        _run_alembic_upgrade(db_url)
        from app.core.database import get_engine

        inspector = inspect(get_engine(db_url))
        tables = set(inspector.get_table_names())
        assert EXPECTED_TABLES.issubset(tables)

        _run_alembic_downgrade(db_url)
        clear_database_caches()
        inspector_after = inspect(get_engine(db_url))
        remaining = set(inspector_after.get_table_names())
        assert EXPECTED_TABLES.isdisjoint(remaining)
    finally:
        clear_database_caches()


def test_crud_and_relationships_across_all_14_models(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'crud_test.db').as_posix()}"
    try:
        _run_alembic_upgrade(db_url)

        # CREATE all 14 entities
        with session_scope(db_url) as db:
            user = User(
                email="alex.kim@nexus.local",
                username="akim",
                full_name="Alex Kim",
                hashed_password="hashed-password-placeholder",
                role="delivery_lead",
            )
            coding_agent = Agent(
                slug="coding-agent",
                name="Coding",
                framework="mock",
                role="coding",
                status="running",
                config_metadata={"max_tokens": 4096},
            )
            review_agent = Agent(
                slug="code-review-agent",
                name="Code Review",
                framework="langchain",
                role="code_review",
                status="blocked",
            )
            db.add_all([user, coding_agent, review_agent])
            db.flush()

            capability = AgentCapability(
                agent_id=coding_agent.id,
                capability_name="code_generation",
                description="Generates service modules and tests",
            )
            workflow = Workflow(
                project_key="fintech",
                project_name="FinTech Core Migration",
                name="Release v3 Pipeline",
                status="running",
                progress_percent=48,
                created_by_id=user.id,
            )
            db.add_all([capability, workflow])
            db.flush()

            stage = WorkflowStage(
                workflow_id=workflow.id,
                agent_id=coding_agent.id,
                stage_key="coding",
                name="Coding",
                stage_order=5,
                status="failed",
                progress_percent=64,
                status_summary="API Integration Failed",
            )
            db.add(stage)
            db.flush()

            task = Task(
                workflow_id=workflow.id,
                stage_id=stage.id,
                assigned_agent_id=coding_agent.id,
                title="Implement Stripe v3 webhook handler",
                status="failed",
                priority=1,
                input_payload={"endpoint": "/v3/webhooks/stripe"},
            )
            db.add(task)
            db.flush()

            execution = AgentExecutionHistory(
                agent_id=coding_agent.id,
                workflow_id=workflow.id,
                task_id=task.id,
                correlation_id="corr-001",
                attempt_number=1,
                status="failed",
                error_message="HTTP 401 signature verification failed",
                duration_ms=4120,
            )
            db.add(execution)
            db.flush()

            log_entry = Log(
                workflow_id=workflow.id,
                agent_id=coding_agent.id,
                task_id=task.id,
                execution_id=execution.id,
                level="ERROR",
                source="coding-agent",
                message="Webhook HMAC-SHA256 header mismatch",
            )
            event = AgentEvent(
                agent_id=coding_agent.id,
                workflow_id=workflow.id,
                event_type="agent.failed",
                severity="error",
                payload={"http_status": 401},
            )
            failure = FailureRecord(
                workflow_id=workflow.id,
                agent_id=coding_agent.id,
                task_id=task.id,
                execution_id=execution.id,
                severity="high",
                error_code="HTTP_401",
                error_message="Stripe v3 webhook signature verification failed",
                recovery_steps=["Inspect secret", "Patch verifier", "Retry Coding Agent"],
                impacted_agents=["code-review-agent"],
            )
            dependency = AgentDependency(
                workflow_id=workflow.id,
                source_agent_id=coding_agent.id,
                target_agent_id=review_agent.id,
                dependency_type="hard",
            )
            cost = CostRecord(
                workflow_id=workflow.id,
                agent_id=coding_agent.id,
                task_id=task.id,
                execution_id=execution.id,
                model_name="simulated-gpt",
                provider="simulated",
                prompt_tokens=1200,
                completion_tokens=800,
                total_tokens=2000,
                cost_usd=Decimal("0.042500"),
            )
            approval = HumanApprovalRequest(
                workflow_id=workflow.id,
                agent_id=coding_agent.id,
                task_id=task.id,
                requested_by_id=user.id,
                title="Coding Agent retry request",
                description="Apply Stripe webhook HMAC patch and re-run build.",
                action_type="retry_agent",
                status="pending",
            )
            notification = Notification(
                user_id=user.id,
                workflow_id=workflow.id,
                severity="error",
                category="failure",
                title="Coding Agent P1 Failure",
                message="4 downstream agents impacted",
            )
            db.add_all([log_entry, event, failure, dependency, cost, approval, notification])
            db.flush()

            user_id = user.id
            workflow_id = workflow.id
            approval_id = approval.id
            coding_agent_id = coding_agent.id
            assert approval_id is not None

        # READ & UPDATE
        with session_scope(db_url) as db:
            loaded_wf = db.scalar(select(Workflow).where(Workflow.id == workflow_id))
            assert loaded_wf is not None
            assert loaded_wf.project_key == "fintech"
            assert len(loaded_wf.stages) == 1
            assert len(loaded_wf.tasks) == 1
            assert len(loaded_wf.dependencies) == 1
            assert loaded_wf.cost_records[0].cost_usd == Decimal("0.042500")

            loaded_approval = db.scalar(
                select(HumanApprovalRequest).where(HumanApprovalRequest.id == approval_id)
            )
            assert loaded_approval is not None
            loaded_approval.status = "approved"
            loaded_approval.reviewed_by_id = user_id

            loaded_notif = db.scalar(select(Notification).where(Notification.user_id == user_id))
            assert loaded_notif is not None
            loaded_notif.is_read = True

        # Verify UPDATE persisted and test constraint enforcement
        with session_scope(db_url) as db:
            updated_approval = db.scalar(
                select(HumanApprovalRequest).where(HumanApprovalRequest.id == approval_id)
            )
            assert updated_approval is not None
            assert updated_approval.status == "approved"
            assert updated_approval.reviewed_by_id == user_id

        with pytest.raises(IntegrityError):
            with session_scope(db_url) as db:
                db.add(
                    AgentDependency(
                        workflow_id=workflow_id,
                        source_agent_id=coding_agent_id,
                        target_agent_id=coding_agent_id,
                        dependency_type="hard",
                    )
                )

        # DELETE workflow and confirm cascading cleanup
        with session_scope(db_url) as db:
            wf_to_delete = db.scalar(select(Workflow).where(Workflow.id == workflow_id))
            assert wf_to_delete is not None
            db.delete(wf_to_delete)

        with session_scope(db_url) as db:
            assert db.scalar(select(Workflow).where(Workflow.id == workflow_id)) is None
            assert db.scalar(select(Task).where(Task.workflow_id == workflow_id)) is None
            assert db.scalar(select(FailureRecord).where(FailureRecord.workflow_id == workflow_id)) is None
            # Agent still exists after workflow deletion
            assert db.scalar(select(Agent).where(Agent.id == coding_agent_id)) is not None
    finally:
        clear_database_caches()
