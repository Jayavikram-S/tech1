"""Simulated mock AI agents package isolated from core backend logic."""

from app.integrations.agents.mock.agents import (
    ArchitectureDesignMockAgent,
    ProjectPlanningMockAgent,
    RequirementAnalysisMockAgent,
    create_default_mock_agents,
    register_default_mock_agents,
)
from app.integrations.agents.mock.base_mock import BaseMockAgent

__all__ = [
    "BaseMockAgent",
    "RequirementAnalysisMockAgent",
    "ProjectPlanningMockAgent",
    "ArchitectureDesignMockAgent",
    "create_default_mock_agents",
    "register_default_mock_agents",
]
