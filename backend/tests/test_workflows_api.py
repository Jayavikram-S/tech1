"""Phase 5 unit and integration tests for workflow orchestration, NetworkX DAG, and APIs."""

import asyncio
from pathlib import Path
import time

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest

from app.core.config import Settings
from app.core.database import clear_database_caches
from app.core.exceptions import ValidationError
from app.main import create_app
from app.orchestration import (
    DEFAULT_SDLC_DEPENDENCIES,
    DEFAULT_SDLC_STAGES,
    DependencyEdge,
    DependencyManager,
    TaskScheduler,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _setup_migrated_app(tmp_path: Path):
    db_path = tmp_path / "workflows_api.db"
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
    return create_app(settings_override=settings)


def test_dependency_manager_validates_dag_cycles_and_parallel_layers() -> None:
    dm = DependencyManager()
    stage_keys = [s.stage_key for s in DEFAULT_SDLC_STAGES]
    graph = dm.build_graph(stage_keys, list(DEFAULT_SDLC_DEPENDENCIES))
    layers = dm.get_execution_layers(graph)

    assert layers[0] == ["requirement-analysis"]
    assert layers[1] == ["project-planning"]
    assert layers[2] == ["architecture-design"]
    assert layers[3] == ["coding", "ui-ux-design"]
    assert "security" in layers[5] and "testing" in layers[5]

    # Cycle detection
    with pytest.raises(ValidationError, match="Circular stage dependency"):
        dm.build_graph(
            ["a", "b", "c"],
            [
                DependencyEdge("a", "b"),
                DependencyEdge("b", "c"),
                DependencyEdge("c", "a"),
            ],
        )

    # Self-loop detection
    with pytest.raises(ValidationError, match="cannot depend on itself"):
        dm.build_graph(["a", "b"], [DependencyEdge("a", "a")])

    # Unknown stage detection
    with pytest.raises(ValidationError, match="Unknown target stage"):
        dm.build_graph(["a", "b"], [DependencyEdge("a", "missing")])


async def test_task_scheduler_executes_independent_stages_in_parallel() -> None:
    dm = DependencyManager()
    graph = dm.build_graph(
        ["root", "branch_a", "branch_b", "join"],
        [
            DependencyEdge("root", "branch_a"),
            DependencyEdge("root", "branch_b"),
            DependencyEdge("branch_a", "join"),
            DependencyEdge("branch_b", "join"),
        ],
    )
    scheduler = TaskScheduler(dm, max_concurrency=4)
    initial = {k: "pending" for k in graph.nodes}

    async def fake_exec(stage_key: str) -> str:
        if stage_key in {"branch_a", "branch_b"}:
            await asyncio.sleep(0.06)
        else:
            await asyncio.sleep(0.01)
        return "completed"

    t0 = time.perf_counter()
    res = await scheduler.schedule(graph, initial, fake_exec)
    elapsed = time.perf_counter() - t0

    assert res.parallel_waves == [["root"], ["branch_a", "branch_b"], ["join"]]
    assert all(st == "completed" for st in res.final_statuses.values())
    # If sequential, branch_a + branch_b alone would take >= 0.12s; parallel finishes ~0.08s
    assert elapsed < 0.115


def test_workflow_10_stages_prerequisites_failure_blocking_and_resume(tmp_path: Path) -> None:
    app = _setup_migrated_app(tmp_path)
    try:
        with TestClient(app) as client:
            # 1. Create 10-stage workflow
            create_resp = client.post(
                "/api/v1/workflows",
                json={
                    "project_key": "fintech",
                    "project_name": "FinTech Core Migration",
                    "name": "Release v3 Pipeline",
                    "description": "End-to-end 10-stage SDLC orchestration",
                },
            )
            assert create_resp.status_code == 201
            wf = create_resp.json()
            wf_id = wf["id"]
            assert len(wf["stages"]) == 10
            assert [s["name"] for s in wf["stages"]] == [
                "Requirement Analysis",
                "Project Planning",
                "Architecture Design",
                "UI/UX Design",
                "Coding",
                "Code Review",
                "Testing",
                "Security",
                "Deployment",
                "Monitoring",
            ]
            assert ["coding", "ui-ux-design"] in wf["execution_layers"]

            # 2. Prevent dependent stage from starting before prerequisites complete
            blocked_run = client.post(f"/api/v1/workflows/{wf_id}/stages/coding/run", json={})
            assert blocked_run.status_code == 409
            assert "prerequisite" in blocked_run.json()["error"]["message"].lower()

            # 3. Assign custom agent to coding stage
            custom_agent = client.post(
                "/api/v1/agents",
                json={
                    "slug": "custom-coder",
                    "name": "Custom Coding Agent",
                    "framework": "mock",
                    "role": "coding",
                },
            ).json()
            assign_resp = client.patch(
                f"/api/v1/workflows/{wf_id}/stages/coding/agent",
                json={"agent_identifier": custom_agent["id"]},
            )
            assert assign_resp.status_code == 200
            coding_stage = next(
                s for s in assign_resp.json()["stages"] if s["stage_key"] == "coding"
            )
            assert coding_stage["agent_id"] == custom_agent["id"]

            # 4. Run stage 1 individually, verify progress increments to 10%
            stage1 = client.post(
                f"/api/v1/workflows/{wf_id}/stages/requirement-analysis/run",
                json={},
            )
            assert stage1.status_code == 200
            assert stage1.json()["workflow"]["progress_percent"] == 10

            # 5. Start workflow with simulated failure at Coding stage
            fail_run = client.post(
                f"/api/v1/workflows/{wf_id}/start",
                json={
                    "max_concurrency": 4,
                    "stage_overrides": {
                        "coding": {
                            "simulate_failure": True,
                            "failure_reason": "Stripe v3 webhook HMAC mismatch",
                        }
                    },
                },
            )
            assert fail_run.status_code == 200
            fail_body = fail_run.json()
            assert fail_body["halted_reason"] == "failed"
            assert "coding" in fail_body["failed_stages"]
            # Downstream stages blocked by Coding failure
            assert set(fail_body["blocked_stages"]) == {
                "code-review",
                "testing",
                "security",
                "deployment",
                "monitoring",
            }
            # Parallel sibling UI/UX Design still completed independently
            stage_map = {s["stage_key"]: s for s in fail_body["workflow"]["stages"]}
            assert stage_map["ui-ux-design"]["status"] == "completed"
            assert stage_map["coding"]["status"] == "failed"
            assert stage_map["code-review"]["status"] == "blocked"
            assert fail_body["workflow"]["status"] == "failed"

            # 6. Pause and Resume workflow cleanly to 100% completion
            pause_resp = client.post(f"/api/v1/workflows/{wf_id}/pause")
            assert pause_resp.status_code == 200
            assert pause_resp.json()["status"] == "paused"

            resume_resp = client.post(f"/api/v1/workflows/{wf_id}/resume", json={})
            assert resume_resp.status_code == 200
            resumed_wf = resume_resp.json()["workflow"]
            assert resumed_wf["status"] == "completed"
            assert resumed_wf["progress_percent"] == 100
            assert all(s["status"] == "completed" for s in resumed_wf["stages"])

            # Cannot cancel completed workflow -> 409
            assert client.post(f"/api/v1/workflows/{wf_id}/cancel").status_code == 409

            # 7. Verify tasks and execution history endpoints
            tasks_resp = client.get(f"/api/v1/workflows/{wf_id}/tasks")
            assert tasks_resp.status_code == 200
            assert tasks_resp.json()["total"] >= 10

            exec_resp = client.get(f"/api/v1/workflows/{wf_id}/executions")
            assert exec_resp.status_code == 200
            assert exec_resp.json()["total"] >= 10
    finally:
        clear_database_caches()


def test_workflow_dependencies_update_cancel_and_openapi(tmp_path: Path) -> None:
    app = _setup_migrated_app(tmp_path)
    try:
        with TestClient(app) as client:
            wf = client.post(
                "/api/v1/workflows",
                json={
                    "project_key": "erp",
                    "project_name": "Acme Cloud ERP",
                    "name": "Custom DAG Pipeline",
                },
            ).json()
            wf_id = wf["id"]

            # Cyclic dependency update rejected with 422
            bad_dep = client.put(
                f"/api/v1/workflows/{wf_id}/dependencies",
                json={
                    "dependencies": [
                        {"source_stage_key": "requirement-analysis", "target_stage_key": "coding"},
                        {"source_stage_key": "coding", "target_stage_key": "requirement-analysis"},
                    ]
                },
            )
            assert bad_dep.status_code == 422

            # Valid custom parallel dependencies accepted
            good_dep = client.put(
                f"/api/v1/workflows/{wf_id}/dependencies",
                json={
                    "dependencies": [
                        {"source_stage_key": "requirement-analysis", "target_stage_key": "project-planning"},
                        {"source_stage_key": "requirement-analysis", "target_stage_key": "architecture-design"},
                        {"source_stage_key": "requirement-analysis", "target_stage_key": "ui-ux-design"},
                    ]
                },
            )
            assert good_dep.status_code == 200
            layers = good_dep.json()["execution_layers"]
            assert "project-planning" in layers[1]
            assert "architecture-design" in layers[1]
            assert "ui-ux-design" in layers[1]

            # Cancel workflow and confirm subsequent start is blocked (409)
            cancel_resp = client.post(f"/api/v1/workflows/{wf_id}/cancel")
            assert cancel_resp.status_code == 200
            assert cancel_resp.json()["status"] == "cancelled"
            assert client.post(f"/api/v1/workflows/{wf_id}/start", json={}).status_code == 409

            # List workflows filtering
            list_resp = client.get("/api/v1/workflows?project_key=erp&status=cancelled")
            assert list_resp.status_code == 200
            assert list_resp.json()["total"] == 1

            # Verify OpenAPI schema exposes workflow routes
            paths = client.get("/openapi.json").json()["paths"]
            assert "/api/v1/workflows" in paths
            assert "/api/v1/workflows/{workflow_id}/start" in paths
            assert "/api/v1/workflows/{workflow_id}/pause" in paths
            assert "/api/v1/workflows/{workflow_id}/resume" in paths
            assert "/api/v1/workflows/{workflow_id}/cancel" in paths
            assert "/api/v1/workflows/{workflow_id}/dependencies" in paths
            assert "/api/v1/workflows/{workflow_id}/stages/{stage_key}/run" in paths
    finally:
        clear_database_caches()
