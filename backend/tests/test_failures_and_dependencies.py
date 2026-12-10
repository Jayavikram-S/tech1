"""Phase 7 tests for failure detection, transient tolerance, and NetworkX dependency analysis."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings
from app.core.database import clear_database_caches, session_scope
from app.main import create_app
from app.models import Agent, Task, Workflow

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _setup_migrated_app(tmp_path: Path):
    db_path = tmp_path / "failures_deps.db"
    db_url = f"sqlite:///{db_path.as_posix()}"

    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")

    settings = Settings(
        _env_file=None,
        ENVIRONMENT="test",
        DEBUG=False,
        LOG_LEVEL="WARNING",
        LOG_FORMAT="json",
        DATABASE_URL=db_url,
        REGISTER_DEFAULT_MOCK_AGENTS=True,
        HEARTBEAT_STALE_SECONDS=30,
        HEARTBEAT_MISS_TOLERANCE=2,
        TASK_TIMEOUT_SECONDS=60,
        REPEATED_FAILURE_THRESHOLD=3,
        REPEATED_FAILURE_WINDOW_MINUTES=60,
    )
    return create_app(settings_override=settings), db_url


def test_failure_impact_analysis_and_dependency_graph_endpoints(tmp_path: Path) -> None:
    app, _ = _setup_migrated_app(tmp_path)
    try:
        with TestClient(app) as client:
            wf = client.post(
                "/api/v1/workflows",
                json={
                    "project_key": "fintech",
                    "project_name": "FinTech Core Migration",
                    "name": "Failure Impact Pipeline",
                },
            ).json()
            wf_id = wf["id"]

            # Trigger Coding stage failure inside workflow
            run_resp = client.post(
                f"/api/v1/workflows/{wf_id}/start",
                json={
                    "stage_overrides": {
                        "coding": {
                            "simulate_failure": True,
                            "failure_reason": "Stripe v3 webhook signature verification failed (HTTP 401)",
                        }
                    }
                },
            )
            assert run_resp.status_code == 200

            # 1. GET /api/v1/failures
            failures_resp = client.get(f"/api/v1/failures?workflow_id={wf_id}")
            assert failures_resp.status_code == 200
            failures = failures_resp.json()
            assert failures["total"] >= 1
            failure_id = failures["items"][0]["id"]

            # 2. GET /api/v1/failures/{failure_id}
            detail_resp = client.get(f"/api/v1/failures/{failure_id}")
            assert detail_resp.status_code == 200
            assert detail_resp.json()["severity"] == "high"
            assert "401" in detail_resp.json()["error_message"]

            # Missing failure -> 404
            assert client.get(f"/api/v1/failures/{uuid.uuid4()}").status_code == 404

            # 3. GET /api/v1/failures/{failure_id}/impact
            impact_resp = client.get(f"/api/v1/failures/{failure_id}/impact")
            assert impact_resp.status_code == 200
            impact = impact_resp.json()
            assert impact["failed_stage_key"] == "coding"
            assert impact["direct_impacted_stages"] == ["code-review"]
            assert set(impact["indirect_impacted_stages"]) == {
                "testing",
                "security",
                "deployment",
                "monitoring",
            }
            assert len(impact["impacted_agents"]) == 5
            assert "impacting 5 downstream stage(s)" in impact["explanation"]

            # 4. GET /api/v1/dependencies
            deps_resp = client.get(f"/api/v1/dependencies?workflow_id={wf_id}")
            assert deps_resp.status_code == 200
            assert deps_resp.json()["total"] == 11
            assert deps_resp.json()["items"][0]["source_agent_slug"] is not None

            # 5. GET /api/v1/workflows/{workflow_id}/dependency-graph
            graph_resp = client.get(f"/api/v1/workflows/{wf_id}/dependency-graph")
            assert graph_resp.status_code == 200
            graph = graph_resp.json()
            assert graph["is_acyclic"] is True
            assert len(graph["nodes"]) == 10
            assert len(graph["edges"]) == 11
            assert set(graph["blocked_stages"]) == {
                "code-review",
                "testing",
                "security",
                "deployment",
                "monitoring",
            }
            assert "requirement-analysis" in graph["critical_path"]
            assert "monitoring" in graph["critical_path"]

            # 6. Resolve failure
            resolve_resp = client.post(
                f"/api/v1/failures/{failure_id}/resolve",
                json={"resolution_notes": "Rotated Stripe webhook secret"},
            )
            assert resolve_resp.status_code == 200
            assert resolve_resp.json()["is_resolved"] is True
    finally:
        clear_database_caches()


def test_detection_sweep_timeouts_transient_heartbeats_blocked_tasks_and_repeated_failures(
    tmp_path: Path,
) -> None:
    app, db_url = _setup_migrated_app(tmp_path)
    try:
        with TestClient(app) as client:
            wf = client.post(
                "/api/v1/workflows",
                json={
                    "project_key": "medsync",
                    "project_name": "MedSync HIPAA Portal",
                    "name": "Failure Sweep Pipeline",
                },
            ).json()
            wf_id = uuid.UUID(wf["id"])

            # Seed:
            # 1) A timed-out running task on coding stage
            # 2) A queued downstream task on code-review stage (should be marked blocked)
            # 3) An active agent with stale heartbeat (1st miss = transient warning, 2nd miss = failure)
            with session_scope(db_url) as db:
                wf_row = db.scalar(select(Workflow).where(Workflow.id == wf_id))
                assert wf_row is not None
                stages = {s.stage_key: s for s in wf_row.stages}
                coding_stage = stages["coding"]
                review_stage = stages["code-review"]

                timed_out_task = Task(
                    workflow_id=wf_row.id,
                    stage_id=coding_stage.id,
                    assigned_agent_id=coding_stage.agent_id,
                    title="Long-running code generation",
                    status="running",
                    started_at=datetime.now(timezone.utc) - timedelta(seconds=180),
                )
                queued_downstream = Task(
                    workflow_id=wf_row.id,
                    stage_id=review_stage.id,
                    assigned_agent_id=review_stage.agent_id,
                    title="Queued Code Review",
                    status="queued",
                )
                db.add_all([timed_out_task, queued_downstream])

                hb_agent = db.scalar(select(Agent).where(Agent.slug == "project-planning"))
                assert hb_agent is not None
                hb_agent.last_heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=90)

            # Trigger 3 execution failures on requirement-analysis to test repeated failure detection
            for idx in range(3):
                client.post(
                    "/api/v1/agents/requirement-analysis/start",
                    json={
                        "title": f"Repeated fail {idx}",
                        "simulate_failure": True,
                        "failure_reason": "Simulated recurring parser error",
                    },
                )

            # Sweep 1: single heartbeat miss -> transient warning ONLY (no MISSING_HEARTBEAT failure yet!)
            sweep1 = client.post("/api/v1/failures/detect", json={}).json()
            sweep1_codes = {f["error_code"] for f in sweep1["detected_failures"]}
            assert "TASK_TIMEOUT" in sweep1_codes
            assert "DEPENDENCY_FAILURE" in sweep1_codes
            assert "REPEATED_EXECUTION_FAILURE" in sweep1_codes
            assert "MISSING_HEARTBEAT" not in sweep1_codes
            assert len(sweep1["transient_warnings"]) == 1
            assert len(sweep1["timed_out_task_ids"]) == 1
            assert len(sweep1["blocked_task_ids"]) == 1
            assert len(sweep1["repeated_failure_agent_ids"]) == 1

            # Verify repeated failure severity escalated to critical
            crit = client.get("/api/v1/failures?error_code=REPEATED_EXECUTION_FAILURE").json()
            assert crit["total"] == 1
            assert crit["items"][0]["severity"] == "critical"

            # Sweep 2: second consecutive heartbeat miss -> confirms MISSING_HEARTBEAT failure!
            sweep2 = client.post("/api/v1/failures/detect", json={}).json()
            sweep2_codes = {f["error_code"] for f in sweep2["detected_failures"]}
            assert "MISSING_HEARTBEAT" in sweep2_codes

            # Verify OpenAPI schema exposes all Phase 7 endpoints
            paths = client.get("/openapi.json").json()["paths"]
            assert "/api/v1/failures" in paths
            assert "/api/v1/failures/{failure_id}" in paths
            assert "/api/v1/failures/{failure_id}/impact" in paths
            assert "/api/v1/dependencies" in paths
            assert "/api/v1/workflows/{workflow_id}/dependency-graph" in paths
    finally:
        clear_database_caches()
