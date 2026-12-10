"""Phase 4 integration tests for all 10 Agent Management REST API endpoints."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings
from app.core.database import clear_database_caches, session_scope
from app.main import create_app
from app.models import AgentEvent, AgentExecutionHistory, CostRecord, FailureRecord, Log

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _setup_migrated_app(tmp_path: Path):
    db_path = tmp_path / "agents_api.db"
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
    )
    return create_app(settings_override=settings), db_url


def test_agent_crud_pagination_and_filtering(tmp_path: Path) -> None:
    app, _ = _setup_migrated_app(tmp_path)
    try:
        with TestClient(app) as client:
            # 1. Startup sync seeded the 3 default mock agents
            list_resp = client.get("/api/v1/agents")
            assert list_resp.status_code == 200
            list_body = list_resp.json()
            assert list_body["total"] == 3
            assert len(list_body["items"]) == 3

            # Pagination check
            paged = client.get("/api/v1/agents?limit=2&offset=1")
            assert paged.status_code == 200
            assert len(paged.json()["items"]) == 2
            assert paged.json()["total"] == 3

            # 2. Register a new agent (201)
            create_payload = {
                "slug": "code-review-agent",
                "name": "Code Review Agent",
                "framework": "mock",
                "role": "code_review",
                "description": "Reviews pull requests and enforces lint rules.",
                "version": "1.2.0",
                "capabilities": [
                    {
                        "capability_name": "static_analysis",
                        "description": "Analyze code diffs for defects",
                    }
                ],
            }
            created_resp = client.post("/api/v1/agents", json=create_payload)
            assert created_resp.status_code == 201
            created = created_resp.json()
            agent_id = created["id"]
            assert created["slug"] == "code-review-agent"
            assert created["capabilities"][0]["capability_name"] == "static_analysis"

            # Duplicate slug -> 409
            dup_resp = client.post("/api/v1/agents", json=create_payload)
            assert dup_resp.status_code == 409
            assert dup_resp.json()["error"]["code"] == "CONFLICT"

            # Invalid slug -> 422
            bad_resp = client.post(
                "/api/v1/agents",
                json={"slug": "INVALID SLUG!", "name": "Bad", "role": "test"},
            )
            assert bad_resp.status_code == 422

            # Filter by search query & role
            filtered = client.get("/api/v1/agents?q=Review&role=code_review")
            assert filtered.status_code == 200
            assert filtered.json()["total"] == 1
            assert filtered.json()["items"][0]["slug"] == "code-review-agent"

            # 3. Retrieve agent details by UUID and by slug
            by_id = client.get(f"/api/v1/agents/{agent_id}")
            by_slug = client.get("/api/v1/agents/code-review-agent")
            assert by_id.status_code == 200
            assert by_slug.status_code == 200
            assert by_id.json()["id"] == by_slug.json()["id"]

            # Missing agent -> 404
            missing = client.get("/api/v1/agents/does-not-exist")
            assert missing.status_code == 404
            assert missing.json()["error"]["code"] == "RESOURCE_NOT_FOUND"

            # 4. Update agent information (PATCH)
            patch_resp = client.patch(
                f"/api/v1/agents/{agent_id}",
                json={
                    "description": "Updated review agent description",
                    "version": "1.3.0",
                    "capabilities": [
                        {"capability_name": "security_lint"},
                        {"capability_name": "complexity_check"},
                    ],
                },
            )
            assert patch_resp.status_code == 200
            patched = patch_resp.json()
            assert patched["version"] == "1.3.0"
            assert len(patched["capabilities"]) == 2

            # 5. Soft-deactivate (DELETE default) then hard-delete
            deactivate_resp = client.delete(f"/api/v1/agents/{agent_id}")
            assert deactivate_resp.status_code == 200
            assert deactivate_resp.json()["is_active"] is False
            assert deactivate_resp.json()["deleted"] is False

            # Deactivated agent cannot start -> 409
            blocked_start = client.post(f"/api/v1/agents/{agent_id}/start", json={})
            assert blocked_start.status_code == 409

            # Deactivated agent health -> healthy=False
            deactivated_health = client.get(f"/api/v1/agents/{agent_id}/health")
            assert deactivated_health.status_code == 200
            assert deactivated_health.json()["healthy"] is False

            # Hard delete -> 200 then 404
            hard_del = client.delete(f"/api/v1/agents/{agent_id}?hard_delete=true")
            assert hard_del.status_code == 200
            assert hard_del.json()["deleted"] is True
            assert client.get(f"/api/v1/agents/{agent_id}").status_code == 404
    finally:
        clear_database_caches()


def test_agent_execution_lifecycle_history_status_and_health(tmp_path: Path) -> None:
    app, db_url = _setup_migrated_app(tmp_path)
    try:
        with TestClient(app) as client:
            # Execute all three default mock agents via REST API
            for slug in ("requirement-analysis", "project-planning", "architecture-design"):
                health_resp = client.get(f"/api/v1/agents/{slug}/health")
                assert health_resp.status_code == 200
                health_data = health_resp.json()
                assert health_data["healthy"] is True
                assert health_data["runtime_attached"] is True

                start_resp = client.post(
                    f"/api/v1/agents/{slug}/start",
                    json={
                        "title": f"Execute {slug}",
                        "input_payload": {"project_name": "FinTech Core Migration"},
                    },
                )
                assert start_resp.status_code == 200
                exec_body = start_resp.json()
                assert exec_body["execution_id"] is not None
                assert exec_body["status"] == "completed"
                assert exec_body["progress"] == 100
                assert exec_body["token_usage"]["total_tokens"] > 0
                assert float(exec_body["estimated_cost"]) > 0.0

                status_resp = client.get(f"/api/v1/agents/{slug}/status")
                assert status_resp.status_code == 200
                assert status_resp.json()["status"] == "completed"
                assert status_resp.json()["progress"] == 100

            # Trigger simulated failure on requirement-analysis
            fail_resp = client.post(
                "/api/v1/agents/requirement-analysis/start",
                json={
                    "title": "Broken requirements input",
                    "simulate_failure": True,
                    "failure_reason": "Corrupted specification payload",
                },
            )
            assert fail_resp.status_code == 200
            fail_body = fail_resp.json()
            assert fail_body["status"] == "failed"
            assert fail_body["error_message"] == "Corrupted specification payload"

            # Stop endpoint
            stop_resp = client.post(
                "/api/v1/agents/requirement-analysis/stop",
                json={"reason": "Manual operator halt"},
            )
            assert stop_resp.status_code == 200
            assert stop_resp.json()["status"] == "stopped"

            # Execution history pagination and status filter
            hist_all = client.get("/api/v1/agents/requirement-analysis/executions")
            assert hist_all.status_code == 200
            assert hist_all.json()["total"] == 2

            hist_failed = client.get("/api/v1/agents/requirement-analysis/executions?status=failed")
            assert hist_failed.status_code == 200
            assert hist_failed.json()["total"] == 1
            assert hist_failed.json()["items"][0]["error_message"] == "Corrupted specification payload"

            # Register external framework agent without runtime adapter -> 503 on start, healthy=False
            ext_resp = client.post(
                "/api/v1/agents",
                json={
                    "slug": "crewai-security",
                    "name": "CrewAI Security Agent",
                    "framework": "crewai",
                    "role": "security",
                },
            )
            assert ext_resp.status_code == 201
            assert client.get("/api/v1/agents/crewai-security/health").json()["healthy"] is False
            assert client.post("/api/v1/agents/crewai-security/start", json={}).status_code == 503

        # Verify persisted telemetry records in database
        with session_scope(db_url) as db:
            executions = list(db.scalars(select(AgentExecutionHistory)).all())
            logs = list(db.scalars(select(Log)).all())
            events = list(db.scalars(select(AgentEvent)).all())
            costs = list(db.scalars(select(CostRecord)).all())
            failures = list(db.scalars(select(FailureRecord)).all())
            assert len(executions) == 4
            assert len(logs) >= 4
            assert len(events) >= 4
            assert len(costs) == 4
            assert len(failures) == 1
    finally:
        clear_database_caches()


def test_openapi_documents_all_10_agent_endpoints(tmp_path: Path) -> None:
    app, _ = _setup_migrated_app(tmp_path)
    try:
        with TestClient(app) as client:
            schema = client.get("/openapi.json").json()

        paths = schema["paths"]
        assert "post" in paths["/api/v1/agents"]
        assert "get" in paths["/api/v1/agents"]
        assert "get" in paths["/api/v1/agents/{agent_id}"]
        assert "patch" in paths["/api/v1/agents/{agent_id}"]
        assert "delete" in paths["/api/v1/agents/{agent_id}"]
        assert "post" in paths["/api/v1/agents/{agent_id}/start"]
        assert "post" in paths["/api/v1/agents/{agent_id}/stop"]
        assert "get" in paths["/api/v1/agents/{agent_id}/status"]
        assert "get" in paths["/api/v1/agents/{agent_id}/health"]
        assert "get" in paths["/api/v1/agents/{agent_id}/executions"]
    finally:
        clear_database_caches()
