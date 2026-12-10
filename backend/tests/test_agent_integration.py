"""Phase 3 integration tests for mock agents, communication contract, and adapter layer."""

import asyncio
from decimal import Decimal

import pytest

from app.core.exceptions import ConflictError, NotFoundError
from app.integrations.agents import (
    AgentAdapterRegistry,
    AgentFramework,
    AgentRuntimeStatus,
    AgentTaskRequest,
    ExternalFrameworkAdapter,
)
from app.integrations.agents.mock import (
    ArchitectureDesignMockAgent,
    ProjectPlanningMockAgent,
    RequirementAnalysisMockAgent,
    register_default_mock_agents,
)
from app.services.agent_gateway import AgentIntegrationGateway

REQUIRED_CONTRACT_FIELDS = {
    "agent_id",
    "agent_name",
    "framework",
    "status",
    "task_id",
    "workflow_id",
    "progress",
    "started_at",
    "completed_at",
    "execution_time",
    "token_usage",
    "estimated_cost",
    "error_message",
}


def _build_gateway(*, step_delay_seconds: float = 0.005) -> AgentIntegrationGateway:
    registry = AgentAdapterRegistry()
    register_default_mock_agents(registry, step_delay_seconds=step_delay_seconds)
    return AgentIntegrationGateway(registry=registry)


def test_mock_agents_registration_and_identification() -> None:
    gateway = _build_gateway()
    registrations = gateway.list_agents()

    assert len(registrations) == 3
    names = {reg.agent_name for reg in registrations}
    assert names == {
        "Requirement Analysis Agent",
        "Project Planning Agent",
        "Architecture Design Agent",
    }
    for reg in registrations:
        assert reg.framework == AgentFramework.MOCK
        assert len(reg.capabilities) >= 3

    # Lookup by slug and by agent_id both work
    by_slug = gateway.get_agent_registration("requirement-analysis")
    by_id = gateway.get_agent_registration("mock-requirement-analysis")
    assert by_slug.agent_id == by_id.agent_id

    # Duplicate registration is rejected cleanly
    with pytest.raises(ConflictError):
        gateway.register_agent(RequirementAnalysisMockAgent())

    # Unknown agent lookup raises NotFoundError
    with pytest.raises(NotFoundError):
        gateway.get_agent_registration("nonexistent-agent")


@pytest.mark.parametrize(
    ("identifier", "expected_name", "expected_output_key"),
    [
        ("requirement-analysis", "Requirement Analysis Agent", "user_stories_count"),
        ("project-planning", "Project Planning Agent", "sprint_count"),
        ("architecture-design", "Architecture Design Agent", "components"),
    ],
)
async def test_all_three_mock_agents_execute_through_integration_layer(
    identifier: str,
    expected_name: str,
    expected_output_key: str,
) -> None:
    gateway = _build_gateway()

    initial_status = await gateway.get_agent_status(identifier)
    assert initial_status.status == AgentRuntimeStatus.IDLE
    assert initial_status.progress == 0

    request = AgentTaskRequest(
        task_id=f"task-{identifier}",
        workflow_id="wf-fintech-001",
        title=f"Run {expected_name}",
        input_payload={"project_name": "FinTech Core Migration"},
    )
    result = await gateway.start_agent(identifier, request)

    # Verify every common contract field is present and valid
    dumped = result.model_dump()
    assert REQUIRED_CONTRACT_FIELDS.issubset(dumped.keys())
    assert result.agent_name == expected_name
    assert result.framework == AgentFramework.MOCK
    assert result.status == AgentRuntimeStatus.COMPLETED
    assert result.task_id == f"task-{identifier}"
    assert result.workflow_id == "wf-fintech-001"
    assert result.progress == 100
    assert result.started_at is not None
    assert result.completed_at is not None
    assert result.execution_time is not None and result.execution_time >= 0.0
    assert result.token_usage.total_tokens > 0
    assert result.token_usage.total_tokens == (
        result.token_usage.prompt_tokens + result.token_usage.completion_tokens
    )
    assert result.estimated_cost > Decimal("0")
    assert result.error_message is None
    assert result.output is not None and expected_output_key in result.output

    # Structured logs & lifecycle events emitted
    assert any(log.level == "INFO" for log in result.logs)
    event_types = [ev.event_type for ev in result.events]
    assert "agent.started" in event_types
    assert "agent.progress" in event_types
    assert "agent.completed" in event_types

    # Subsequent status call matches completed state
    latest = await gateway.get_agent_status(identifier)
    assert latest.status == AgentRuntimeStatus.COMPLETED
    assert latest.progress == 100


async def test_mock_agent_failure_simulation_emits_error_events_and_logs() -> None:
    gateway = _build_gateway()
    request = AgentTaskRequest(
        task_id="task-fail-01",
        workflow_id="wf-fintech-001",
        title="Analyze broken requirements",
        simulate_failure=True,
        failure_reason="Missing stakeholder security compliance matrix",
    )

    result = await gateway.start_agent("requirement-analysis", request)

    assert result.status == AgentRuntimeStatus.FAILED
    assert result.error_message == "Missing stakeholder security compliance matrix"
    assert 0 < result.progress < 100
    assert result.token_usage.total_tokens > 0
    assert result.estimated_cost > Decimal("0")
    assert any(log.level == "ERROR" for log in result.logs)
    assert any(ev.event_type == "agent.failed" and ev.severity == "error" for ev in result.events)


async def test_mock_agent_stop_and_health_check() -> None:
    slow_agent = ArchitectureDesignMockAgent(step_delay_seconds=0.08)
    registry = AgentAdapterRegistry()
    registry.register(slow_agent)
    registry.register(RequirementAnalysisMockAgent(step_delay_seconds=0.005))
    registry.register(ProjectPlanningMockAgent(step_delay_seconds=0.005))
    gateway = AgentIntegrationGateway(registry=registry)

    health_list = await gateway.check_all_health()
    assert len(health_list) == 3
    assert all(item.healthy is True for item in health_list)

    # Start slow agent and stop it mid-flight
    task = asyncio.create_task(
        gateway.start_agent(
            "architecture-design",
            AgentTaskRequest(task_id="task-stop-01", workflow_id="wf-01"),
        )
    )
    await asyncio.sleep(0.05)
    stopped_snapshot = await gateway.stop_agent(
        "architecture-design",
        task_id="task-stop-01",
        reason="Operator paused workflow",
    )
    final_state = await task

    assert stopped_snapshot.status == AgentRuntimeStatus.STOPPED
    assert final_state.status == AgentRuntimeStatus.STOPPED
    assert final_state.progress < 100
    assert any(ev.event_type == "agent.stopped" for ev in final_state.events)

    # Simulated degraded health check
    slow_agent.set_healthy(False)
    degraded = await gateway.check_agent_health("architecture-design")
    assert degraded.healthy is False


async def test_external_framework_adapter_replaces_mock_without_core_changes() -> None:
    gateway = _build_gateway()

    async def simulated_langchain_runner(req: AgentTaskRequest) -> dict:
        return {
            "summary": f"LangChain chain executed for {req.title}",
            "token_usage": {"prompt_tokens": 500, "completion_tokens": 250, "model_name": "gpt-4o"},
            "estimated_cost": "0.006250",
        }

    langchain_agent = ExternalFrameworkAdapter(
        agent_id="lc-requirement-analysis",
        slug="requirement-analysis",
        agent_name="LangChain Requirement Agent",
        framework=AgentFramework.LANGCHAIN,
        role="requirement_analysis",
        description="LangChain-backed replacement for Requirement Analysis Agent",
        capabilities=["analyze_requirements"],
        runner=simulated_langchain_runner,
    )

    # Swap out the mock agent with the LangChain adapter using replace=True
    gateway.register_agent(langchain_agent, replace=True)

    lc_agents = gateway.list_agents(framework=AgentFramework.LANGCHAIN)
    assert len(lc_agents) == 1
    assert lc_agents[0].agent_id == "lc-requirement-analysis"

    res = await gateway.start_agent(
        "requirement-analysis",
        AgentTaskRequest(task_id="task-lc-1", workflow_id="wf-01", title="Analyze ERP brief"),
    )
    assert res.framework == AgentFramework.LANGCHAIN
    assert res.status == AgentRuntimeStatus.COMPLETED
    assert res.progress == 100
    assert res.token_usage.total_tokens == 750
    assert res.estimated_cost == Decimal("0.006250")
    assert (await gateway.check_agent_health("requirement-analysis")).healthy is True
