"""Phase 8 unit and integration tests for cost monitoring, provenance, and analytics APIs."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.database import clear_database_caches
from app.integrations.agents import (
    AgentExecutionState,
    AgentFramework,
    AgentRuntimeStatus,
    AgentTaskRequest,
    ExternalFrameworkAdapter,
    TokenUsage,
)
from app.main import create_app
from app.monitoring import CostCalculatorService

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _setup_migrated_app(tmp_path: Path, *, pricing_config: dict | None = None):
    db_path = tmp_path / "costs_analytics.db"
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
        PROVIDER_PRICING_CONFIG=pricing_config or {},
    )
    return create_app(settings_override=settings)


def test_cost_calculator_never_invents_vendor_pricing() -> None:
    calc = CostCalculatorService(
        {
            "custom-model-x": {
                "prompt_per_1k_usd": "0.002000",
                "completion_per_1k_usd": "0.006000",
                "pricing_source": "operator_contract_2026",
            }
        }
    )

    # 1. Adapter-reported cost preserved verbatim
    reported_state = AgentExecutionState(
        agent_id="lc-1",
        agent_name="LangChain Agent",
        framework=AgentFramework.LANGCHAIN,
        status=AgentRuntimeStatus.COMPLETED,
        token_usage=TokenUsage(prompt_tokens=1000, completion_tokens=500, total_tokens=1500, model_name="ext"),
        estimated_cost=Decimal("0.012345"),
        cost_type="reported",
        pricing_source="adapter_reported",
    )
    r1 = calc.resolve_execution_cost(provider="langchain", state=reported_state)
    assert r1.cost_type == "reported"
    assert r1.cost_usd == Decimal("0.012345")
    assert r1.pricing_source == "adapter_reported"

    # 2. Operator-configured pricing table applied when unconfigured by adapter
    configured_state = AgentExecutionState(
        agent_id="ag-1",
        agent_name="AutoGen Agent",
        framework=AgentFramework.AUTOGEN,
        status=AgentRuntimeStatus.COMPLETED,
        token_usage=TokenUsage(
            prompt_tokens=1000,
            completion_tokens=500,
            total_tokens=1500,
            model_name="custom-model-x",
        ),
        cost_type="unconfigured",
        pricing_source="unconfigured_provider",
    )
    r2 = calc.resolve_execution_cost(provider="autogen", state=configured_state)
    assert r2.cost_type == "configured"
    assert r2.cost_usd == Decimal("0.005000")
    assert r2.pricing_source == "operator_contract_2026"

    # 3. Unknown external model without config -> stays $0.000000 unconfigured (never invented!)
    unknown_state = AgentExecutionState(
        agent_id="cw-1",
        agent_name="CrewAI Agent",
        framework=AgentFramework.CREWAI,
        status=AgentRuntimeStatus.COMPLETED,
        token_usage=TokenUsage(prompt_tokens=1000, completion_tokens=500, total_tokens=1500, model_name="unknown-vendor"),
        cost_type="unconfigured",
        pricing_source="unconfigured_provider",
    )
    r3 = calc.resolve_execution_cost(provider="crewai", state=unknown_state)
    assert r3.cost_type == "unconfigured"
    assert r3.cost_usd == Decimal("0.000000")


def test_cost_monitoring_and_analytics_endpoints_end_to_end(tmp_path: Path) -> None:
    app = _setup_migrated_app(
        tmp_path,
        pricing_config={
            "operator-configured-model": {
                "prompt_per_1k_usd": "0.001000",
                "completion_per_1k_usd": "0.002000",
                "pricing_source": "custom_env_rate",
            }
        },
    )
    try:
        with TestClient(app) as client:
            # Attach an external adapter that reports actual adapter cost
            async def lc_runner(req: AgentTaskRequest) -> dict:
                return {
                    "summary": "External reported execution",
                    "token_usage": {
                        "prompt_tokens": 2000,
                        "completion_tokens": 1000,
                        "model_name": "external-reported-model",
                    },
                    "estimated_cost": "0.025000",
                    "pricing_source": "adapter_reported",
                }

            client.post(
                "/api/v1/agents",
                json={
                    "slug": "lc-reported-agent",
                    "name": "LangChain Reported Agent",
                    "framework": "langchain",
                    "role": "coding",
                },
            )
            app.state.agent_gateway.register_agent(
                ExternalFrameworkAdapter(
                    agent_id="lc-reported-agent",
                    slug="lc-reported-agent",
                    agent_name="LangChain Reported Agent",
                    framework=AgentFramework.LANGCHAIN,
                    role="coding",
                    description="Reports cost from adapter",
                    capabilities=["code_generation"],
                    runner=lc_runner,
                )
            )
            assert client.post("/api/v1/agents/lc-reported-agent/start", json={}).status_code == 200

            # Run a full 10-stage simulated workflow (generates simulated costs across 10 tasks)
            wf = client.post(
                "/api/v1/workflows",
                json={
                    "project_key": "fintech",
                    "project_name": "FinTech Core Migration",
                    "name": "Cost Tracked Workflow",
                },
            ).json()
            wf_id = wf["id"]
            assert client.post(f"/api/v1/workflows/{wf_id}/start", json={}).status_code == 200

            # 1. GET /api/v1/costs (all + cost_type filter + date range)
            all_costs = client.get("/api/v1/costs")
            assert all_costs.status_code == 200
            assert all_costs.json()["total"] == 11

            reported_only = client.get("/api/v1/costs?cost_type=reported")
            assert reported_only.status_code == 200
            assert reported_only.json()["total"] == 1
            rep_item = reported_only.json()["items"][0]
            assert Decimal(rep_item["cost_usd"]) == Decimal("0.025000")
            assert rep_item["pricing_source"] == "adapter_reported"
            assert rep_item["duration_ms"] is not None

            sim_only = client.get("/api/v1/costs?cost_type=simulated")
            assert sim_only.status_code == 200
            assert sim_only.json()["total"] == 10
            assert sim_only.json()["items"][0]["pricing_source"] == "simulated_baseline_v1"

            # Future start_time returns 0 records (date-range filter check)
            future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
            empty_range = client.get("/api/v1/costs", params={"start_time": future})
            assert empty_range.status_code == 200
            assert empty_range.json()["total"] == 0

            # 2. GET /api/v1/costs/agents
            agent_costs = client.get("/api/v1/costs/agents")
            assert agent_costs.status_code == 200
            agent_body = agent_costs.json()
            assert len(agent_body["items"]) == 11
            assert Decimal(agent_body["total_cost_usd"]) > Decimal("0.025000")
            assert agent_body["items"][0]["agent_slug"] == "lc-reported-agent"
            assert Decimal(agent_body["items"][0]["reported_cost_usd"]) == Decimal("0.025000")
            assert Decimal(agent_body["items"][0]["simulated_cost_usd"]) == Decimal("0.000000")

            # 3. GET /api/v1/costs/workflows
            wf_costs = client.get("/api/v1/costs/workflows")
            assert wf_costs.status_code == 200
            wf_items = wf_costs.json()["items"]
            wf_entry = next(w for w in wf_items if w["workflow_id"] == wf_id)
            assert wf_entry["tasks_count"] == 10
            assert Decimal(wf_entry["simulated_cost_usd"]) > Decimal("0")
            assert Decimal(wf_entry["cost_per_task_usd"]) > Decimal("0")

            # 4. GET /api/v1/costs/summary (distinguishes simulated vs reported + trends)
            summary_resp = client.get("/api/v1/costs/summary?granularity=hour")
            assert summary_resp.status_code == 200
            summary = summary_resp.json()
            assert summary["executions_count"] == 11
            assert Decimal(summary["reported_cost_usd"]) == Decimal("0.025000")
            assert Decimal(summary["simulated_cost_usd"]) > Decimal("0")
            assert Decimal(summary["total_cost_usd"]) == (
                Decimal(summary["reported_cost_usd"])
                + Decimal(summary["simulated_cost_usd"])
                + Decimal(summary["configured_cost_usd"])
            )
            assert summary["highest_cost_agent"]["agent_slug"] == "lc-reported-agent"
            assert len(summary["trends"]) >= 1

            # 5. GET /api/v1/analytics/overview
            overview_resp = client.get("/api/v1/analytics/overview?project_key=fintech")
            assert overview_resp.status_code == 200
            overview = overview_resp.json()
            assert overview["total_projects"] == 1
            assert overview["completed_workflows"] == 1
            assert overview["total_executions"] == 11
            assert overview["success_rate_percent"] == 100.0
            assert Decimal(overview["cost_summary"]["total_cost_usd"]) == Decimal(summary["total_cost_usd"])

            # Verify OpenAPI schema exposes all 5 Phase 8 endpoints
            paths = client.get("/openapi.json").json()["paths"]
            assert "/api/v1/costs" in paths
            assert "/api/v1/costs/agents" in paths
            assert "/api/v1/costs/workflows" in paths
            assert "/api/v1/costs/summary" in paths
            assert "/api/v1/analytics/overview" in paths
    finally:
        clear_database_caches()
