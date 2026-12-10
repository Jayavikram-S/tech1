"""Workflow orchestration primitives and SDLC pipeline templates."""

from dataclasses import dataclass

from app.orchestration.dependency_manager import DependencyEdge, DependencyManager
from app.orchestration.scheduler import ScheduleResult, TaskScheduler


@dataclass(frozen=True)
class StageTemplate:
    """Default SDLC stage blueprint."""

    stage_key: str
    name: str
    stage_order: int
    role: str
    description: str


DEFAULT_SDLC_STAGES: tuple[StageTemplate, ...] = (
    StageTemplate(
        stage_key="requirement-analysis",
        name="Requirement Analysis",
        stage_order=1,
        role="requirement_analysis",
        description="Analyze stakeholder requirements and extract user stories.",
    ),
    StageTemplate(
        stage_key="project-planning",
        name="Project Planning",
        stage_order=2,
        role="project_planning",
        description="Generate sprint schedules, milestones, and execution plans.",
    ),
    StageTemplate(
        stage_key="architecture-design",
        name="Architecture Design",
        stage_order=3,
        role="architecture_design",
        description="Design system architecture, service contracts, and data models.",
    ),
    StageTemplate(
        stage_key="ui-ux-design",
        name="UI/UX Design",
        stage_order=4,
        role="ui_ux_design",
        description="Produce UI component specs, tokens, and interaction flows.",
    ),
    StageTemplate(
        stage_key="coding",
        name="Coding",
        stage_order=5,
        role="coding",
        description="Implement application services, integrations, and API handlers.",
    ),
    StageTemplate(
        stage_key="code-review",
        name="Code Review",
        stage_order=6,
        role="code_review",
        description="Review generated code for quality, style, and correctness.",
    ),
    StageTemplate(
        stage_key="testing",
        name="Testing",
        stage_order=7,
        role="testing",
        description="Execute automated unit, integration, and regression test suites.",
    ),
    StageTemplate(
        stage_key="security",
        name="Security",
        stage_order=8,
        role="security",
        description="Run SAST/dependency checks and validate access controls.",
    ),
    StageTemplate(
        stage_key="deployment",
        name="Deployment",
        stage_order=9,
        role="deployment",
        description="Deploy validated artifacts to target staging/canary environments.",
    ),
    StageTemplate(
        stage_key="monitoring",
        name="Monitoring",
        stage_order=10,
        role="monitoring",
        description="Monitor production telemetry, SLOs, and anomaly alerts.",
    ),
)

# Default DAG allows parallel execution of (UI/UX Design || Coding) and (Testing || Security)
DEFAULT_SDLC_DEPENDENCIES: tuple[DependencyEdge, ...] = (
    DependencyEdge("requirement-analysis", "project-planning", "hard"),
    DependencyEdge("project-planning", "architecture-design", "hard"),
    DependencyEdge("architecture-design", "ui-ux-design", "hard"),
    DependencyEdge("architecture-design", "coding", "hard"),
    DependencyEdge("coding", "code-review", "hard"),
    DependencyEdge("ui-ux-design", "testing", "hard"),
    DependencyEdge("code-review", "testing", "hard"),
    DependencyEdge("code-review", "security", "hard"),
    DependencyEdge("testing", "deployment", "hard"),
    DependencyEdge("security", "deployment", "hard"),
    DependencyEdge("deployment", "monitoring", "hard"),
)

__all__ = [
    "DEFAULT_SDLC_DEPENDENCIES",
    "DEFAULT_SDLC_STAGES",
    "DependencyEdge",
    "DependencyManager",
    "ScheduleResult",
    "StageTemplate",
    "TaskScheduler",
]
