"""Phase 6 tests for centralized logging, batched monitoring, heartbeats, and WebSockets."""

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
from app.models import Agent

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _setup_migrated_app(tmp_path: Path):
    db_path = tmp_path / "monitoring_ws.db"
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
    )
    return create_app(settings_override=settings), db_url


def test_centralized_logs_ingestion_normalization_and_filtering(tmp_path: Path) -> None:
    app, _ = _setup_migrated_app(tmp_path)
    try:
        with TestClient(app) as client:
            wf = client.post(
                "/api/v1/workflows",
                json={
                    "project_key": "fintech",
                    "project_name": "FinTech Core Migration",
                    "name": "Log Correlation Pipeline",
                },
            ).json()
            wf_id = wf["id"]
            agent_id = client.get("/api/v1/agents/requirement-analysis").json()["id"]

            # Run stage 1 so a Task exists to correlate with logs
            client.post(f"/api/v1/workflows/{wf_id}/stages/requirement-analysis/run", json={})
            task_id = client.get(f"/api/v1/workflows/{wf_id}/tasks").json()["items"][0]["id"]

            t_old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
            t_now = datetime.now(timezone.utc).isoformat()

            ingest_resp = client.post(
                "/api/v1/logs",
                json={
                    "logs": [
                        {
                            "agent_id": agent_id,
                            "workflow_id": wf_id,
                            "task_id": task_id,
                            "level": "debug",
                            "source": "requirement-analysis",
                            "message": "Trace token parsing initialized",
                            "logged_at": t_old,
                        },
                        {
                            "agent_id": agent_id,
                            "workflow_id": wf_id,
                            "task_id": task_id,
                            "level": "warn",
                            "source": "requirement-analysis",
                            "message": "Ambiguous acceptance criteria detected",
                            "logged_at": t_now,
                        },
                        {
                            "agent_id": agent_id,
                            "workflow_id": wf_id,
                            "task_id": task_id,
                            "level": "err",
                            "source": "requirement-analysis",
                            "message": "Schema validation error in story #14",
                            "context_data": {"story": 14, "code": "E_SCHEMA"},
                            "logged_at": t_now,
                        },
                    ]
                },
            )
            assert ingest_resp.status_code == 201
            ingested = ingest_resp.json()
            assert [row["level"] for row in ingested] == ["DEBUG", "WARNING", "ERROR"]

            # Invalid level -> 422
            bad_level = client.post(
                "/api/v1/logs",
                json={"logs": [{"level": "UNKNOWN", "message": "oops"}]},
            )
            assert bad_level.status_code == 422

            # Missing agent_id -> 404
            missing_agent = client.post(
                "/api/v1/logs",
                json={"logs": [{"agent_id": str(uuid.uuid4()), "message": "oops"}]},
            )
            assert missing_agent.status_code == 404

            # Filter by level=ERROR & agent_id
            err_logs = client.get(f"/api/v1/logs?agent_id={agent_id}&level=ERROR")
            assert err_logs.status_code == 200
            assert err_logs.json()["total"] == 1
            assert err_logs.json()["items"][0]["context_data"]["code"] == "E_SCHEMA"

            # Filter by time range (last 30 minutes)
            cutoff = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
            recent = client.get("/api/v1/logs", params={"agent_id": agent_id, "start_time": cutoff, "q": "Ambiguous"})
            assert recent.status_code == 200
            assert recent.json()["total"] == 1

            # Query lifecycle events
            events = client.get(f"/api/v1/events?workflow_id={wf_id}")
            assert events.status_code == 200
            assert events.json()["total"] >= 1
    finally:
        clear_database_caches()


def test_agent_monitoring_metrics_and_heartbeat_stale_detection(tmp_path: Path) -> None:
    app, db_url = _setup_migrated_app(tmp_path)
    try:
        with TestClient(app) as client:
            # Execute one success and one failure to populate execution stats
            assert (
                client.post(
                    "/api/v1/agents/requirement-analysis/start",
                    json={"title": "Pass run"},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    "/api/v1/agents/requirement-analysis/start",
                    json={"title": "Fail run", "simulate_failure": True},
                ).status_code
                == 200
            )

            # Register an external agent with no runtime adapter -> offline
            client.post(
                "/api/v1/agents",
                json={
                    "slug": "autogen-qa",
                    "name": "AutoGen QA",
                    "framework": "autogen",
                    "role": "testing",
                },
            )

            # Record heartbeat for requirement-analysis
            hb_resp = client.post(
                "/api/v1/monitoring/agents/requirement-analysis/heartbeat",
                json={"status": "idle", "task_progress": 100, "details": {"cpu": 12}},
            )
            assert hb_resp.status_code == 200
            assert hb_resp.json()["online_status"] == "online"

            overview = client.get("/api/v1/monitoring/agents")
            assert overview.status_code == 200
            body = overview.json()
            assert body["total"] == 4
            assert body["online_count"] == 3
            assert body["offline_count"] == 1

            req_snap = client.get("/api/v1/monitoring/agents/requirement-analysis").json()
            assert req_snap["total_executions"] == 2
            assert req_snap["successful_executions"] == 1
            assert req_snap["failed_executions"] == 1
            assert req_snap["execution_duration_ms"] is not None
            assert req_snap["last_heartbeat_at"] is not None
            assert req_snap["online_status"] == "online"

            # Backdate heartbeat to simulate stale agent
            with session_scope(db_url) as db:
                agent = db.scalar(select(Agent).where(Agent.slug == "requirement-analysis"))
                assert agent is not None
                agent.last_heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=120)

            sweep = client.post("/api/v1/monitoring/heartbeats/sweep?stale_after_seconds=30")
            assert sweep.status_code == 200
            sweep_body = sweep.json()
            assert [a["slug"] for a in sweep_body["stale_agents"]] == ["requirement-analysis"]
            assert [a["slug"] for a in sweep_body["offline_agents"]] == ["autogen-qa"]
    finally:
        clear_database_caches()


def test_websocket_real_time_events_for_logs_status_progress_and_alerts(tmp_path: Path) -> None:
    app, _ = _setup_migrated_app(tmp_path)
    try:
        with TestClient(app) as client:
            with client.websocket_connect("/api/v1/ws/dashboard") as ws_dash:
                with client.websocket_connect("/api/v1/ws/logs") as ws_logs:
                    # 1. Ping/pong check
                    ws_dash.send_text("ping")
                    assert ws_dash.receive_json()["event_type"] == "pong"

                    # 2. Log ingestion broadcasts to both /ws/logs and /ws/dashboard
                    client.post(
                        "/api/v1/logs",
                        json={"logs": [{"level": "INFO", "source": "ci", "message": "Build started"}]},
                    )
                    log_msg = ws_logs.receive_json()
                    dash_log_msg = ws_dash.receive_json()
                    assert log_msg["event_type"] == "log.appended"
                    assert log_msg["data"]["message"] == "Build started"
                    assert dash_log_msg["event_type"] == "log.appended"

                    # 3. Failed agent execution broadcasts status_changed, logs, and failure.alert
                    client.post(
                        "/api/v1/agents/requirement-analysis/start",
                        json={
                            "title": "Failing WS test run",
                            "simulate_failure": True,
                            "failure_reason": "Simulated WS failure alert",
                        },
                    )
                    dash_events = []
                    for _ in range(10):
                        ev = ws_dash.receive_json()
                        dash_events.append(ev)
                        if ev["event_type"] == "failure.alert":
                            break

                    event_types = {e["event_type"] for e in dash_events}
                    assert "agent.status_changed" in event_types
                    assert "failure.alert" in event_types

                    # 4. Workflow run broadcasts workflow.progress
                    wf_id = client.post(
                        "/api/v1/workflows",
                        json={
                            "project_key": "retail",
                            "project_name": "RetailOS Checkout v3",
                            "name": "WS Progress Workflow",
                        },
                    ).json()["id"]
                    client.post(f"/api/v1/workflows/{wf_id}/start", json={})

                    wf_events = []
                    for _ in range(30):
                        ev = ws_dash.receive_json()
                        wf_events.append(ev)
                        if ev["event_type"] == "workflow.progress" and ev["data"].get("progress_percent") == 100:
                            break
                    assert any(
                        e["event_type"] == "workflow.progress" and e["data"]["progress_percent"] == 100
                        for e in wf_events
                    )
    finally:
        clear_database_caches()
