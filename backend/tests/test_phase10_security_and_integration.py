"""Phase 10 QA, security hardening, seeded dashboard, and WebSocket integration tests."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest

from app.core.config import Settings
from app.core.database import clear_database_caches
from app.main import create_app

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _setup_migrated_app(
    tmp_path: Path,
    *,
    db_name: str = "phase10.db",
    seed_demo_data: bool = True,
    rate_limit_enabled: bool = True,
    rate_limit_rpm: int = 240,
    rate_limit_auth_rpm: int = 30,
):
    db_path = tmp_path / db_name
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
        JWT_SECRET_KEY=SecretStr("phase10-test-only-signing-secret-32chars"),
        REGISTER_DEFAULT_MOCK_AGENTS=True,
        SEED_DEMO_DATA=seed_demo_data,
        RATE_LIMIT_ENABLED=rate_limit_enabled,
        RATE_LIMIT_REQUESTS_PER_MINUTE=rate_limit_rpm,
        RATE_LIMIT_AUTH_REQUESTS_PER_MINUTE=rate_limit_auth_rpm,
    )
    return create_app(settings_override=settings)


def test_seeded_demo_data_and_dashboard_endpoints(tmp_path: Path) -> None:
    app = _setup_migrated_app(tmp_path, db_name="seeded.db", seed_demo_data=True)
    try:
        with TestClient(app) as client:
            projects_resp = client.get("/api/v1/projects")
            assert projects_resp.status_code == 200
            projects = projects_resp.json()
            assert {p["project_key"] for p in projects} == {"fintech", "erp", "medsync", "retail"}

            overview_resp = client.get("/api/v1/dashboard/overview?project_key=fintech")
            assert overview_resp.status_code == 200
            overview = overview_resp.json()
            assert overview["project_key"] == "fintech"
            assert overview["kpis"]["total_client_projects"] == 4
            assert overview["kpis"]["total_ai_agents"] == 10
            assert overview["kpis"]["active_failures"] >= 1
            assert overview["kpis"]["pending_approvals"] >= 3
            assert len(overview["active_workflow"]["stages"]) == 10
            assert overview["active_failure"]["error_code"] == "HTTP_401"
            assert len(overview["recent_activities"]) >= 5
            assert len(overview["pending_approvals"]) >= 3
            assert overview["cost_summary"]["total_tokens"] > 0

            settings_resp = client.get("/api/v1/settings")
            assert settings_resp.status_code == 200
            settings_data = settings_resp.json()
            assert settings_data["demo_mode"] is True
            assert "langchain" in settings_data["supported_frameworks"]
            assert settings_data["human_approval_enforced"] is True

            for q, keyword in [
                ("What is the current project progress?", "FinTech"),
                ("Why did an agent fail?", "401"),
                ("Which agent has the highest AI cost?", "tokens"),
            ]:
                ai_resp = client.post(
                    "/api/v1/ai/query",
                    json={"project_key": "fintech", "question": q},
                )
                assert ai_resp.status_code == 200
                assert keyword.lower() in ai_resp.json()["answer"].lower()
    finally:
        clear_database_caches()


def test_security_headers_and_error_redaction(tmp_path: Path) -> None:
    app = _setup_migrated_app(tmp_path, db_name="security.db", seed_demo_data=False)
    try:
        with TestClient(app) as client:
            health = client.get("/health")
            assert health.status_code == 200
            assert health.headers["X-Content-Type-Options"] == "nosniff"
            assert health.headers["X-Frame-Options"] == "DENY"
            assert health.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
            assert "camera=()" in health.headers["Permissions-Policy"]

            not_found = client.get("/api/v1/agents/does-not-exist")
            assert not_found.status_code == 404
            err = not_found.json()
            assert err["error"]["code"] == "RESOURCE_NOT_FOUND"
            assert "Traceback" not in not_found.text
            assert "JWT_SECRET_KEY" not in not_found.text
    finally:
        clear_database_caches()


def test_rate_limiting_enforces_429_with_retry_after(tmp_path: Path) -> None:
    app = _setup_migrated_app(
        tmp_path,
        db_name="ratelimit.db",
        seed_demo_data=False,
        rate_limit_enabled=True,
        rate_limit_rpm=10,
        rate_limit_auth_rpm=5,
    )
    try:
        with TestClient(app) as client:
            for _ in range(10):
                assert client.get("/api/v1/projects").status_code == 200
            limited = client.get("/api/v1/projects")
            assert limited.status_code == 429
            assert "Retry-After" in limited.headers
            assert limited.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"

            # Auth endpoints have their own stricter bucket
            for _ in range(5):
                r = client.post("/api/v1/auth/login", json={"username": "unknown_user", "password": "wrongpassword"})
                assert r.status_code == 401
            r_limited = client.post("/api/v1/auth/login", json={"username": "unknown_user", "password": "wrongpassword"})
            assert r_limited.status_code == 429
    finally:
        clear_database_caches()


def test_production_security_guardrails() -> None:
    insecure = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DEBUG=True,
        JWT_SECRET_KEY=SecretStr("short"),
        CORS_ORIGINS=["*"],
    )
    issues = insecure.validate_production_security()
    assert len(issues) == 4

    secure = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DEBUG=False,
        DATABASE_URL="postgresql+psycopg2://postgres:secret@localhost:5432/nexus_control_tower",
        JWT_SECRET_KEY=SecretStr("A_Very_Strong_Random_Secret_Key_With_32Plus_Chars!"),
        CORS_ORIGINS=["https://tower.nexus.local"],
    )
    assert secure.validate_production_security() == []

    with pytest.raises(RuntimeError):
        app = create_app(settings_override=insecure)
        with TestClient(app):
            pass


def test_end_to_end_frontend_approval_and_websocket_flow(tmp_path: Path) -> None:
    app = _setup_migrated_app(tmp_path, db_name="e2e.db", seed_demo_data=True)
    try:
        with TestClient(app) as client:
            reg = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "lead_kim@nexus.local",
                    "username": "lead_kim",
                    "full_name": "Alex Kim",
                    "password": "StrongPassword123!",
                    "role": "delivery_lead",
                },
            )
            assert reg.status_code == 201
            login = client.post(
                "/api/v1/auth/login",
                json={"username": "lead_kim", "password": "StrongPassword123!"},
            )
            assert login.status_code == 200
            token = login.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            overview_before = client.get("/api/v1/dashboard/overview?project_key=fintech").json()
            initial_pending = overview_before["kpis"]["pending_approvals"]
            target_approval = overview_before["pending_approvals"][0]

            with client.websocket_connect("/api/v1/ws/dashboard") as ws:
                ws.send_text("ping")
                pong = ws.receive_json()
                assert pong["event_type"] == "pong"

                approve_resp = client.post(
                    f"/api/v1/approvals/{target_approval['id']}/approve",
                    headers=headers,
                    json={"decision_notes": "Verified Stripe HMAC secret in vault."},
                )
                assert approve_resp.status_code == 200
                assert approve_resp.json()["approval"]["status"] == "approved"

                events = [ws.receive_json()]
                # Also allow control.action_executed / notification broadcasts if any queued
                event_types = {e["event_type"] for e in events}
                assert "approval.decided" in event_types

            overview_after = client.get("/api/v1/dashboard/overview?project_key=fintech").json()
            assert overview_after["kpis"]["pending_approvals"] == initial_pending - 1
    finally:
        clear_database_caches()
