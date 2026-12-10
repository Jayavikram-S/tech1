"""Shared simulated execution engine for mock AI agents (zero paid API calls)."""

from abc import abstractmethod
import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import time
from typing import Any

from app.integrations.agents.base import BaseAgentAdapter
from app.integrations.agents.contract import (
    AgentEventMessage,
    AgentExecutionState,
    AgentFramework,
    AgentHealthStatus,
    AgentLogEntry,
    AgentRegistrationPayload,
    AgentRuntimeStatus,
    AgentTaskRequest,
    TokenUsage,
)

# Simulated per-1K token rates (USD) for deterministic offline cost modeling (not vendor pricing)
_PROMPT_RATE_PER_1K = Decimal("0.001500")
_COMPLETION_RATE_PER_1K = Decimal("0.004500")
_SIMULATED_PRICING_SOURCE = "simulated_baseline_v1"
_SIMULATED_PRICING_CONFIG = {
    "mode": "simulated",
    "prompt_rate_per_1k_usd": "0.001500",
    "completion_rate_per_1k_usd": "0.004500",
}


class BaseMockAgent(BaseAgentAdapter):
    """Base simulated agent implementing registration, progress, logs, events, cost, and stop."""

    def __init__(
        self,
        *,
        agent_id: str,
        slug: str,
        agent_name: str,
        role: str,
        description: str,
        capabilities: list[str],
        base_prompt_tokens: int,
        base_completion_tokens: int,
        step_delay_seconds: float = 0.01,
        model_name: str = "nexus-mock-sdlc-v1",
        version: str = "1.0.0",
    ) -> None:
        self._agent_id = agent_id
        self._slug = slug
        self._agent_name = agent_name
        self._role = role
        self._description = description
        self._capabilities = list(capabilities)
        self._base_prompt_tokens = base_prompt_tokens
        self._base_completion_tokens = base_completion_tokens
        self._step_delay_seconds = max(0.0, step_delay_seconds)
        self._model_name = model_name
        self._version = version

        self._stop_event = asyncio.Event()
        self._healthy = True
        self._state = AgentExecutionState(
            agent_id=self._agent_id,
            agent_name=self._agent_name,
            framework=AgentFramework.MOCK,
            status=AgentRuntimeStatus.IDLE,
            progress=0,
            token_usage=TokenUsage(model_name=self._model_name),
        )

    @property
    def agent_id(self) -> str:
        return self._agent_id

    def set_healthy(self, healthy: bool) -> None:
        """Toggle simulated health status for testing health probes."""
        self._healthy = healthy

    def get_registration(self) -> AgentRegistrationPayload:
        return AgentRegistrationPayload(
            agent_id=self._agent_id,
            slug=self._slug,
            agent_name=self._agent_name,
            framework=AgentFramework.MOCK,
            role=self._role,
            description=self._description,
            version=self._version,
            capabilities=self._capabilities,
        )

    def _log(self, level: str, message: str, context: dict[str, Any] | None = None) -> AgentLogEntry:
        return AgentLogEntry(
            level=level,
            source=self._slug,
            message=message,
            context=context or {},
        )

    def _event(
        self,
        event_type: str,
        severity: str,
        request: AgentTaskRequest | None,
        payload: dict[str, Any] | None = None,
    ) -> AgentEventMessage:
        return AgentEventMessage(
            event_type=event_type,
            severity=severity,
            agent_id=self._agent_id,
            task_id=request.task_id if request else self._state.task_id,
            workflow_id=request.workflow_id if request else self._state.workflow_id,
            payload=payload or {},
        )

    def _calculate_usage_and_cost(self, scale: float) -> tuple[TokenUsage, Decimal]:
        prompt_tokens = max(0, int(round(self._base_prompt_tokens * scale)))
        completion_tokens = max(0, int(round(self._base_completion_tokens * scale)))
        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            model_name=self._model_name,
        )
        cost = (
            (Decimal(prompt_tokens) / Decimal(1000)) * _PROMPT_RATE_PER_1K
            + (Decimal(completion_tokens) / Decimal(1000)) * _COMPLETION_RATE_PER_1K
        ).quantize(Decimal("0.000001"))
        return usage, cost

    @abstractmethod
    def _simulation_steps(self) -> list[tuple[int, str]]:
        """Return ordered `(progress_percent, status_message)` stages for this mock agent."""

    @abstractmethod
    def _build_output(self, request: AgentTaskRequest) -> dict[str, Any]:
        """Produce domain-specific simulated output payload for the completed task."""

    async def start(self, request: AgentTaskRequest) -> AgentExecutionState:
        self._stop_event.clear()
        started_at = datetime.now(timezone.utc)
        t0 = time.perf_counter()

        logs: list[AgentLogEntry] = [
            self._log(
                "INFO",
                f"{self._agent_name} started task '{request.title}'.",
                {"task_id": request.task_id, "workflow_id": request.workflow_id},
            )
        ]
        events: list[AgentEventMessage] = [
            self._event("agent.started", "info", request, {"title": request.title})
        ]

        self._state = AgentExecutionState(
            agent_id=self._agent_id,
            agent_name=self._agent_name,
            framework=AgentFramework.MOCK,
            status=AgentRuntimeStatus.RUNNING,
            task_id=request.task_id,
            workflow_id=request.workflow_id,
            progress=0,
            started_at=started_at,
            token_usage=TokenUsage(model_name=self._model_name),
            logs=list(logs),
            events=list(events),
        )

        simulate_failure = bool(
            request.simulate_failure or request.input_payload.get("simulate_failure", False)
        )
        steps = self._simulation_steps()

        for idx, (progress, step_msg) in enumerate(steps):
            if self._stop_event.is_set():
                return self._finalize_stopped(request, started_at, t0, logs, events)

            if self._step_delay_seconds > 0:
                await asyncio.sleep(self._step_delay_seconds)

            if self._stop_event.is_set():
                return self._finalize_stopped(request, started_at, t0, logs, events)

            # Fail deterministically mid-run when failure simulation is requested
            if simulate_failure and idx == max(1, len(steps) // 2):
                reason = (
                    request.failure_reason
                    or str(request.input_payload.get("failure_reason") or "")
                    or f"Simulated execution failure in {self._agent_name}."
                )
                elapsed = round(time.perf_counter() - t0, 4)
                usage, cost = self._calculate_usage_and_cost(scale=progress / 100.0)
                logs.append(self._log("ERROR", reason, {"progress": progress}))
                events.append(
                    self._event(
                        "agent.failed",
                        "error",
                        request,
                        {"progress": progress, "error_message": reason},
                    )
                )
                self._state = AgentExecutionState(
                    agent_id=self._agent_id,
                    agent_name=self._agent_name,
                    framework=AgentFramework.MOCK,
                    status=AgentRuntimeStatus.FAILED,
                    task_id=request.task_id,
                    workflow_id=request.workflow_id,
                    progress=progress,
                    started_at=started_at,
                    completed_at=datetime.now(timezone.utc),
                    execution_time=elapsed,
                    token_usage=usage,
                    estimated_cost=cost,
                    cost_type="simulated",
                    pricing_source=_SIMULATED_PRICING_SOURCE,
                    pricing_config=dict(_SIMULATED_PRICING_CONFIG),
                    error_message=reason,
                    logs=logs,
                    events=events,
                )
                return self._state

            self._state.progress = progress
            logs.append(self._log("INFO", step_msg, {"progress": progress}))
            events.append(
                self._event("agent.progress", "info", request, {"progress": progress, "step": step_msg})
            )

        elapsed = round(time.perf_counter() - t0, 4)
        completed_at = datetime.now(timezone.utc)
        usage, cost = self._calculate_usage_and_cost(scale=1.0)
        output = self._build_output(request)

        logs.append(
            self._log(
                "INFO",
                f"{self._agent_name} completed task successfully.",
                {"execution_time": elapsed, "total_tokens": usage.total_tokens, "cost_usd": str(cost)},
            )
        )
        events.append(
            self._event(
                "agent.completed",
                "info",
                request,
                {"progress": 100, "execution_time": elapsed, "estimated_cost": str(cost)},
            )
        )

        self._state = AgentExecutionState(
            agent_id=self._agent_id,
            agent_name=self._agent_name,
            framework=AgentFramework.MOCK,
            status=AgentRuntimeStatus.COMPLETED,
            task_id=request.task_id,
            workflow_id=request.workflow_id,
            progress=100,
            started_at=started_at,
            completed_at=completed_at,
            execution_time=elapsed,
            token_usage=usage,
            estimated_cost=cost,
            cost_type="simulated",
            pricing_source=_SIMULATED_PRICING_SOURCE,
            pricing_config=dict(_SIMULATED_PRICING_CONFIG),
            output=output,
            logs=logs,
            events=events,
        )
        return self._state

    def _finalize_stopped(
        self,
        request: AgentTaskRequest,
        started_at: datetime,
        t0: float,
        logs: list[AgentLogEntry],
        events: list[AgentEventMessage],
    ) -> AgentExecutionState:
        elapsed = round(time.perf_counter() - t0, 4)
        progress = self._state.progress
        usage, cost = self._calculate_usage_and_cost(scale=max(0.1, progress / 100.0))
        logs.append(self._log("WARNING", f"{self._agent_name} execution stopped.", {"progress": progress}))
        events.append(self._event("agent.stopped", "warning", request, {"progress": progress}))
        self._state = AgentExecutionState(
            agent_id=self._agent_id,
            agent_name=self._agent_name,
            framework=AgentFramework.MOCK,
            status=AgentRuntimeStatus.STOPPED,
            task_id=request.task_id,
            workflow_id=request.workflow_id,
            progress=progress,
            started_at=started_at,
            completed_at=datetime.now(timezone.utc),
            execution_time=elapsed,
            token_usage=usage,
            estimated_cost=cost,
            logs=logs,
            events=events,
        )
        return self._state

    async def stop(self, task_id: str | None = None, reason: str | None = None) -> AgentExecutionState:
        self._stop_event.set()
        if self._state.status != AgentRuntimeStatus.STOPPED:
            previous_status = self._state.status
            self._state.status = AgentRuntimeStatus.STOPPED
            if self._state.completed_at is None:
                self._state.completed_at = datetime.now(timezone.utc)
            level = "WARNING" if previous_status == AgentRuntimeStatus.RUNNING else "INFO"
            self._state.logs.append(
                self._log(
                    level,
                    f"Stop requested for {self._agent_name}{f': {reason}' if reason else '.'}",
                    {"previous_status": previous_status.value},
                )
            )
            self._state.events.append(
                self._event(
                    "agent.stopped",
                    "warning" if previous_status == AgentRuntimeStatus.RUNNING else "info",
                    None,
                    {"task_id": task_id, "reason": reason, "previous_status": previous_status.value},
                )
            )
        return self._state

    async def get_status(self) -> AgentExecutionState:
        return self._state

    async def health_check(self) -> AgentHealthStatus:
        return AgentHealthStatus(
            agent_id=self._agent_id,
            agent_name=self._agent_name,
            framework=AgentFramework.MOCK,
            healthy=self._healthy,
            status=self._state.status,
            details={
                "mode": "simulated",
                "role": self._role,
                "capabilities": self._capabilities,
            },
        )
