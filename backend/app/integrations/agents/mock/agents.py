"""Three concrete simulated SDLC mock agents and registration helpers."""

from typing import Any

from app.integrations.agents.contract import AgentRegistrationPayload, AgentTaskRequest
from app.integrations.agents.mock.base_mock import BaseMockAgent
from app.integrations.agents.registry import AgentAdapterRegistry


class RequirementAnalysisMockAgent(BaseMockAgent):
    """Mock Agent 1: Analyzes project requirements and extracts user stories."""

    def __init__(self, *, step_delay_seconds: float = 0.01) -> None:
        super().__init__(
            agent_id="mock-requirement-analysis",
            slug="requirement-analysis",
            agent_name="Requirement Analysis Agent",
            role="requirement_analysis",
            description="Analyzes project briefs to extract user stories, scope, and constraints.",
            capabilities=[
                "analyze_requirements",
                "parse_user_stories",
                "extract_acceptance_criteria",
            ],
            base_prompt_tokens=1450,
            base_completion_tokens=920,
            step_delay_seconds=step_delay_seconds,
        )

    def _simulation_steps(self) -> list[tuple[int, str]]:
        return [
            (25, "Ingesting project specification and stakeholder inputs"),
            (60, "Extracting functional and non-functional requirements"),
            (85, "Validating acceptance criteria and compliance constraints"),
            (100, "Compiled requirement analysis specification"),
        ]

    def _build_output(self, request: AgentTaskRequest) -> dict[str, Any]:
        project = str(request.input_payload.get("project_name", "NEXUS Client Project"))
        raw_stories = request.input_payload.get("stories")
        story_count = len(raw_stories) if isinstance(raw_stories, list) and raw_stories else 42
        return {
            "project": project,
            "summary": f"Parsed {story_count} user stories",
            "user_stories_count": story_count,
            "functional_requirements": [
                "Multi-agent workflow orchestration with dependency tracking",
                "Human-in-the-loop approval gates for critical stage transitions",
                "Real-time telemetry, cost attribution, and failure diagnostics",
            ],
            "non_functional_requirements": [
                "Sub-second WebSocket dashboard status propagation",
                "Zero hardcoded secrets; environment-driven configuration",
            ],
        }


class ProjectPlanningMockAgent(BaseMockAgent):
    """Mock Agent 2: Generates sprint schedules, task breakdowns, and project plans."""

    def __init__(self, *, step_delay_seconds: float = 0.01) -> None:
        super().__init__(
            agent_id="mock-project-planning",
            slug="project-planning",
            agent_name="Project Planning Agent",
            role="project_planning",
            description="Generates sprint plans, milestone timelines, and execution DAG task lists.",
            capabilities=[
                "generate_project_plan",
                "estimate_milestones",
                "build_sprint_dag",
            ],
            base_prompt_tokens=1680,
            base_completion_tokens=1150,
            step_delay_seconds=step_delay_seconds,
        )

    def _simulation_steps(self) -> list[tuple[int, str]]:
        return [
            (25, "Mapping requirement deliverables into sprint workstreams"),
            (60, "Sequencing task dependencies and critical path milestones"),
            (85, "Estimating effort and assigning SDLC agent stages"),
            (100, "Generated 6-sprint project execution plan"),
        ]

    def _build_output(self, request: AgentTaskRequest) -> dict[str, Any]:
        sprint_count = int(request.input_payload.get("sprints", 6))
        return {
            "summary": f"Generated {sprint_count}-sprint DAG",
            "sprint_count": sprint_count,
            "milestones": [
                {"phase": "Foundation", "sprint": 1, "deliverable": "Requirements & Architecture Sign-off"},
                {"phase": "Core Build", "sprint": 3, "deliverable": "Service APIs & Agent Integration"},
                {"phase": "Verification", "sprint": 5, "deliverable": "Automated QA & Security Audit"},
                {"phase": "Release", "sprint": 6, "deliverable": "Canary Deployment & Monitoring"},
            ],
            "critical_path": [
                "requirement-analysis",
                "project-planning",
                "architecture-design",
            ],
        }


class ArchitectureDesignMockAgent(BaseMockAgent):
    """Mock Agent 3: Generates system architecture specifications and component contracts."""

    def __init__(self, *, step_delay_seconds: float = 0.01) -> None:
        super().__init__(
            agent_id="mock-architecture-design",
            slug="architecture-design",
            agent_name="Architecture Design Agent",
            role="architecture_design",
            description="Produces system topology, service boundaries, data stores, and API specs.",
            capabilities=[
                "generate_architecture",
                "define_api_contracts",
                "design_data_topology",
            ],
            base_prompt_tokens=2100,
            base_completion_tokens=1480,
            step_delay_seconds=step_delay_seconds,
        )

    def _simulation_steps(self) -> list[tuple[int, str]]:
        return [
            (25, "Evaluating workload scale and service boundary requirements"),
            (60, "Designing microservice topology, PostgreSQL schema, and event bus"),
            (85, "Validating security boundaries and fault-isolation patterns"),
            (100, "Approved microservice architecture specification"),
        ]

    def _build_output(self, request: AgentTaskRequest) -> dict[str, Any]:
        style = str(request.input_payload.get("architecture_style", "modular-microservices"))
        return {
            "summary": "Approved microservice spec",
            "architecture_style": style,
            "components": [
                {"name": "API Gateway", "tech": "FastAPI", "responsibility": "REST + WebSocket routing"},
                {"name": "Orchestration Engine", "tech": "NetworkX DAG", "responsibility": "Stage sequencing"},
                {"name": "Persistence", "tech": "PostgreSQL + SQLAlchemy", "responsibility": "State & audit logs"},
                {"name": "Event Bus", "tech": "Async Pub/Sub", "responsibility": "Real-time telemetry"},
            ],
            "security_controls": ["JWT RBAC", "Human-in-the-loop governance gate", "CORS allowlist"],
        }


class GenericMockAgent(BaseMockAgent):
    """Configurable simulated mock agent for dynamically registered API mock agents."""

    def _simulation_steps(self) -> list[tuple[int, str]]:
        return [
            (25, f"Initializing {self._agent_name} context"),
            (65, f"Executing simulated {self._role} workflow step"),
            (100, f"Completed {self._agent_name} execution"),
        ]

    def _build_output(self, request: AgentTaskRequest) -> dict[str, Any]:
        return {
            "summary": f"{self._agent_name} completed '{request.title}'",
            "role": self._role,
            "input_keys": sorted(request.input_payload.keys()),
        }


def create_mock_adapter(
    *,
    agent_id: str,
    slug: str,
    agent_name: str,
    role: str,
    description: str | None = None,
    capabilities: list[str] | None = None,
    version: str = "1.0.0",
    step_delay_seconds: float = 0.01,
) -> BaseMockAgent:
    """Create a simulated mock agent adapter for dynamically registered agents."""
    return GenericMockAgent(
        agent_id=agent_id,
        slug=slug,
        agent_name=agent_name,
        role=role,
        description=description or f"Simulated mock agent for {role}",
        capabilities=list(capabilities or [f"execute_{role}"]),
        base_prompt_tokens=900,
        base_completion_tokens=600,
        step_delay_seconds=step_delay_seconds,
        version=version,
    )


def create_default_mock_agents(*, step_delay_seconds: float = 0.01) -> list[BaseMockAgent]:
    """Instantiate all three Phase 3 simulated SDLC agents."""
    return [
        RequirementAnalysisMockAgent(step_delay_seconds=step_delay_seconds),
        ProjectPlanningMockAgent(step_delay_seconds=step_delay_seconds),
        ArchitectureDesignMockAgent(step_delay_seconds=step_delay_seconds),
    ]


def register_default_mock_agents(
    registry: AgentAdapterRegistry,
    *,
    step_delay_seconds: float = 0.01,
    replace: bool = False,
) -> list[AgentRegistrationPayload]:
    """Register all three default mock agents in the given AgentAdapterRegistry."""
    registrations: list[AgentRegistrationPayload] = []
    for agent in create_default_mock_agents(step_delay_seconds=step_delay_seconds):
        registrations.append(registry.register(agent, replace=replace))
    return registrations
