"""Phase 9 tests for JWT auth, RBAC, human control, approval workflow, notifications, and audit."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import Settings
from app.core.database import clear_database_caches
from app.main import create_app

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _setup_migrated_app(tmp_path: Path):
    db_path = tmp_path / "human_control.db"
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
        JWT_SECRET_KEY=SecretStr("test-only-jwt-signing-secret-phase-9"),
        REGISTER_DEFAULT_MOCK_AGENTS=True,
    )
    return create_app(settings_override=settings)


def _register_and_login(
    client: TestClient,
    *,
    username: str,
    email: str,
    full_name: str,
    role: str,
    password: str = "StrongPass123!",
) -> tuple[str, dict]:
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "username": username,
            "full_name": full_name,
            "password": password,
            "role": role,
        },
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert login.status_code == 200
    body = login.json()
    return body["access_token"], body["user"]


def test_jwt_authentication_and_role_based_authorization(tmp_path: Path) -> None:
    app = _setup_migrated_app(tmp_path)
    try:
        with TestClient(app) as client:
            # Unauthenticated access blocked (401)
            assert client.get("/api/v1/auth/me").status_code == 401
            assert (
                client.post(
                    "/api/v1/control/agents/requirement-analysis/pause",
                    json={"reason": "Should fail"},
                ).status_code
                == 401
            )

            viewer_tok, _ = _register_and_login(
                client,
                username="viewer1",
                email="viewer1@nexus.local",
                full_name="Read Only Viewer",
                role="viewer",
            )
            operator_tok, _ = _register_and_login(
                client,
                username="op1",
                email="op1@nexus.local",
                full_name="Ops Operator",
                role="operator",
            )
            lead_tok, _ = _register_and_login(
                client,
                username="akim",
                email="alex.kim@nexus.local",
                full_name="Alex Kim",
                role="delivery_lead",
            )

            # Duplicate username rejected -> 409
            assert (
                client.post(
                    "/api/v1/auth/register",
                    json={
                        "email": "dup@nexus.local",
                        "username": "akim",
                        "full_name": "Dup",
                        "password": "Password123!",
                        "role": "operator",
                    },
                ).status_code
                == 409
            )

            # Wrong password -> 401
            assert (
                client.post(
                    "/api/v1/auth/login",
                    json={"username": "akim", "password": "wrong"},
                ).status_code
                == 401
            )

            # OAuth2 /token form endpoint & /me
            form_tok = client.post(
                "/api/v1/auth/token",
                data={"username": "akim", "password": "StrongPass123!"},
            )
            assert form_tok.status_code == 200
            me = client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {lead_tok}"},
            )
            assert me.status_code == 200
            assert me.json()["role"] == "delivery_lead"
            assert "hashed_password" not in me.json()

            # Viewer cannot pause/stop/submit approval (403)
            assert (
                client.post(
                    "/api/v1/control/agents/requirement-analysis/pause",
                    headers={"Authorization": f"Bearer {viewer_tok}"},
                    json={"reason": "Unauthorized attempt"},
                ).status_code
                == 403
            )

            # Operator can submit an approval request, but CANNOT approve/reject (403)
            approval_resp = client.post(
                "/api/v1/approvals",
                headers={"Authorization": f"Bearer {operator_tok}"},
                json={
                    "title": "Deploy Canary Release",
                    "description": "Critical production deployment transition",
                    "action_type": "authorize_deploy",
                },
            )
            assert approval_resp.status_code == 201
            approval_id = approval_resp.json()["id"]
            assert approval_resp.json()["status"] == "pending"

            assert (
                client.post(
                    f"/api/v1/approvals/{approval_id}/approve",
                    headers={"Authorization": f"Bearer {operator_tok}"},
                    json={"decision_notes": "Self approve"},
                ).status_code
                == 403
            )
    finally:
        clear_database_caches()


def test_human_control_agent_intervention_retry_cancel_and_audit(tmp_path: Path) -> None:
    app = _setup_migrated_app(tmp_path)
    try:
        with TestClient(app) as client:
            lead_tok, lead_user = _register_and_login(
                client,
                username="akim",
                email="alex.kim@nexus.local",
                full_name="Alex Kim",
                role="delivery_lead",
            )
            headers = {"Authorization": f"Bearer {lead_tok}"}

            # 1. Pause -> Resume -> Stop agent
            p_resp = client.post(
                "/api/v1/control/agents/requirement-analysis/pause",
                headers=headers,
                json={"reason": "Inspecting incoming user stories"},
            )
            assert p_resp.status_code == 200
            assert p_resp.json()["status"] == "paused"

            r_resp = client.post(
                "/api/v1/control/agents/requirement-analysis/resume",
                headers=headers,
                json={"reason": "Stories verified"},
            )
            assert r_resp.status_code == 200
            assert r_resp.json()["status"] == "idle"

            s_resp = client.post(
                "/api/v1/control/agents/requirement-analysis/stop",
                headers=headers,
                json={"reason": "Maintenance window"},
            )
            assert s_resp.status_code == 200
            assert s_resp.json()["status"] == "stopped"

            # 2. Run workflow with failed coding stage, then retry failed task
            wf_id = client.post(
                "/api/v1/workflows",
                json={
                    "project_key": "fintech",
                    "project_name": "FinTech Core Migration",
                    "name": "Human Retry Workflow",
                },
            ).json()["id"]
            client.post(
                f"/api/v1/workflows/{wf_id}/start",
                json={"stage_overrides": {"coding": {"simulate_failure": True}}},
            )
            tasks = client.get(f"/api/v1/workflows/{wf_id}/tasks").json()["items"]
            failed_task = next(t for t in tasks if t["status"] == "failed")

            retry_resp = client.post(
                f"/api/v1/control/tasks/{failed_task['id']}/retry",
                headers=headers,
                json={"reason": "Patched Stripe webhook secret"},
            )
            assert retry_resp.status_code == 200
            assert retry_resp.json()["status"] == "completed"
            assert retry_resp.json()["details"]["retry_count"] == 1

            # 3. Cancel workflow via human control
            cancel_resp = client.post(
                f"/api/v1/control/workflows/{wf_id}/cancel",
                headers=headers,
                json={"reason": "Superseded by release v4"},
            )
            assert cancel_resp.status_code == 200
            assert cancel_resp.json()["status"] == "cancelled"

            # 4. Audit history captured every intervention with actor & reason
            audit = client.get("/api/v1/control/audit", headers=headers).json()
            assert audit["total"] >= 5
            actions = {item["action"] for item in audit["items"]}
            assert {
                "pause_agent",
                "resume_agent",
                "stop_agent",
                "retry_task",
                "cancel_workflow",
            }.issubset(actions)
            assert all(item["actor_username"] == lead_user["username"] for item in audit["items"])
    finally:
        clear_database_caches()


def test_approval_workflow_alerts_non_auto_approval_and_ws_events(tmp_path: Path) -> None:
    app = _setup_migrated_app(tmp_path)
    try:
        with TestClient(app) as client:
            op_tok, _ = _register_and_login(
                client,
                username="op1",
                email="op1@nexus.local",
                full_name="Ops Operator",
                role="operator",
            )
            lead_tok, lead_user = _register_and_login(
                client,
                username="akim",
                email="alex.kim@nexus.local",
                full_name="Alex Kim",
                role="delivery_lead",
            )
            op_headers = {"Authorization": f"Bearer {op_tok}"}
            lead_headers = {"Authorization": f"Bearer {lead_tok}"}

            # Create workflow and run through stages 1-8 so deployment stage is next
            wf_id = client.post(
                "/api/v1/workflows",
                json={
                    "project_key": "retail",
                    "project_name": "RetailOS Checkout v3",
                    "name": "Gated Deployment Pipeline",
                },
            ).json()["id"]
            for stage_key in (
                "requirement-analysis",
                "project-planning",
                "architecture-design",
                "ui-ux-design",
                "coding",
                "code-review",
                "testing",
                "security",
            ):
                assert (
                    client.post(f"/api/v1/workflows/{wf_id}/stages/{stage_key}/run", json={}).status_code
                    == 200
                )

            with client.websocket_connect("/api/v1/ws/dashboard") as ws_dash:
                # Submit critical deployment transition approval (must remain pending)
                req_resp = client.post(
                    "/api/v1/approvals",
                    headers=op_headers,
                    json={
                        "workflow_id": wf_id,
                        "stage_key": "deployment",
                        "title": "Deployment approval",
                        "description": "Pre-authorize staging canary slot.",
                        "action_type": "authorize_deploy",
                    },
                )
                assert req_resp.status_code == 201
                approval_id = req_resp.json()["id"]
                assert req_resp.json()["status"] == "pending"

                # Critical transition cannot run without explicit approval (409)
                blocked_stage = client.post(
                    f"/api/v1/workflows/{wf_id}/stages/deployment/run",
                    json={},
                )
                assert blocked_stage.status_code == 409
                assert "human approval" in blocked_stage.json()["error"]["message"].lower()

                # Delivery lead receives unread notification alert
                notifs = client.get(
                    "/api/v1/notifications?unread_only=true",
                    headers=lead_headers,
                ).json()
                assert notifs["unread_count"] >= 1
                notif_id = notifs["items"][0]["id"]
                read_resp = client.patch(
                    f"/api/v1/notifications/{notif_id}/read",
                    headers=lead_headers,
                )
                assert read_resp.status_code == 200
                assert read_resp.json()["is_read"] is True

                # Approve deployment -> executes deployment stage cleanly
                approve_resp = client.post(
                    f"/api/v1/approvals/{approval_id}/approve",
                    headers=lead_headers,
                    json={"decision_notes": "Canary slot cleared by release lead"},
                )
                assert approve_resp.status_code == 200
                approve_body = approve_resp.json()
                assert approve_body["approval"]["status"] == "approved"
                assert approve_body["approval"]["reviewed_by_id"] == lead_user["id"]
                assert approve_body["executed_action"] == "stage_executed"

                # Re-deciding an already decided approval is rejected (409)
                assert (
                    client.post(
                        f"/api/v1/approvals/{approval_id}/reject",
                        headers=lead_headers,
                        json={"decision_notes": "Too late"},
                    ).status_code
                    == 409
                )

                # Now submit monitoring approval and REJECT it -> stage becomes blocked
                rej_req = client.post(
                    "/api/v1/approvals",
                    headers=op_headers,
                    json={
                        "workflow_id": wf_id,
                        "stage_key": "monitoring",
                        "title": "Enable production alerting",
                        "description": "Hold production monitor activation",
                        "action_type": "critical_transition",
                    },
                ).json()
                rej_resp = client.post(
                    f"/api/v1/approvals/{rej_req['id']}/reject",
                    headers=lead_headers,
                    json={"decision_notes": "Wait for morning shift"},
                )
                assert rej_resp.status_code == 200
                assert rej_resp.json()["approval"]["status"] == "rejected"
                assert rej_resp.json()["downstream_status"] == "blocked"

                # Verify WebSocket received approval.requested and approval.decided events
                ws_events = []
                for _ in range(10):
                    ev = ws_dash.receive_json()
                    ws_events.append(ev)
                    if (
                        ev["event_type"] == "approval.decided"
                        and ev["data"].get("decision") == "rejected"
                    ):
                        break
                ws_types = {e["event_type"] for e in ws_events}
                assert "approval.requested" in ws_types
                assert "approval.decided" in ws_types
    finally:
        clear_database_caches()
