"""Reusable adapter bridge for external agent frameworks (LangChain, AutoGen, CrewAI)."""

from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from decimal import Decimal
import inspect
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

FrameworkRunner = Callable[[AgentTaskRequest], dict[str, Any] | Awaitable[dict[str, Any]]]
HealthProbe = Callable[[], bool | Awaitable[bool]]


class ExternalFrameworkAdapter(BaseAgentAdapter):
    """Wraps a LangChain, AutoGen, CrewAI, or custom runner into BaseAgentAdapter."""

    def __init__(
        self,
        *,
        agent_id: str,
        slug: str,
        agent_name: str,
        framework: AgentFramework,
        role: str,
        description: str,
        runner: FrameworkRunner,
        capabilities: list[str] | None = None,
        version: str = "1.0.0",
        model_name: str = "external-model",
        health_probe: HealthProbe | None = None,
    ) -> None:
        if framework == AgentFramework.MOCK:
            raise ValueError("ExternalFrameworkAdapter is intended for non-mock frameworks.")
        self._agent_id = agent_id
        self._slug = slug
        self._agent_name = agent_name
        self._framework = framework
        self._role = role
        self._description = description
        self._runner = runner
        self._capabilities = list(capabilities or [])
        self._version = version
        self._model_name = model_name
        self._health_probe = health_probe
        self._stop_requested = False

        self._state = AgentExecutionState(
            agent_id=self._agent_id,
            agent_name=self._agent_name,
            framework=self._framework,
            status=AgentRuntimeStatus.IDLE,
            token_usage=TokenUsage(model_name=self._model_name),
        )

    @property
    def agent_id(self) -> str:
        return self._agent_id

    def get_registration(self) -> AgentRegistrationPayload:
        return AgentRegistrationPayload(
            agent_id=self._agent_id,
            slug=self._slug,
            agent_name=self._agent_name,
            framework=self._framework,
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

    async def start(self, request: AgentTaskRequest) -> AgentExecutionState:
        self._stop_requested = False
        started_at = datetime.now(timezone.utc)
        t0 = time.perf_counter()

        logs = [
            self._log(
                "INFO",
                f"Starting external {self._framework.value} agent for task '{request.title}'",
                {"task_id": request.task_id, "workflow_id": request.workflow_id},
            )
        ]
        events = [
            self._event("agent.started", "info", request, {"framework": self._framework.value})
        ]

        self._state = AgentExecutionState(
            agent_id=self._agent_id,
            agent_name=self._agent_name,
            framework=self._framework,
            status=AgentRuntimeStatus.RUNNING,
            task_id=request.task_id,
            workflow_id=request.workflow_id,
            progress=10,
            started_at=started_at,
            token_usage=TokenUsage(model_name=self._model_name),
            logs=list(logs),
            events=list(events),
        )

        try:
            raw = self._runner(request)
            result = await raw if inspect.isawaitable(raw) else raw
            if not isinstance(result, dict):
                result = {"result": result}

            if self._stop_requested:
                elapsed = round(time.perf_counter() - t0, 4)
                logs.append(self._log("WARNING", "Execution stopped by operator request."))
                events.append(self._event("agent.stopped", "warning", request, {}))
                self._state = AgentExecutionState(
                    agent_id=self._agent_id,
                    agent_name=self._agent_name,
                    framework=self._framework,
                    status=AgentRuntimeStatus.STOPPED,
                    task_id=request.task_id,
                    workflow_id=request.workflow_id,
                    progress=self._state.progress,
                    started_at=started_at,
                    completed_at=datetime.now(timezone.utc),
                    execution_time=elapsed,
                    token_usage=TokenUsage(model_name=self._model_name),
                    logs=logs,
                    events=events,
                )
                return self._state

            usage_raw = result.get("token_usage") or {}
            prompt_tokens = int(usage_raw.get("prompt_tokens", 0))
            completion_tokens = int(usage_raw.get("completion_tokens", 0))
            total_tokens = int(usage_raw.get("total_tokens", prompt_tokens + completion_tokens))
            has_reported_cost = result.get("estimated_cost") is not None
            estimated_cost = Decimal(str(result.get("estimated_cost", "0.000000")))
            cost_type = "reported" if has_reported_cost else "unconfigured"
            pricing_source = str(
                result.get("pricing_source")
                or ("adapter_reported" if has_reported_cost else "unconfigured_provider")
            )
            pricing_config = dict(result.get("pricing_config") or {})

            elapsed = round(time.perf_counter() - t0, 4)
            completed_at = datetime.now(timezone.utc)
            logs.append(self._log("INFO", "External agent execution completed.", {"duration_s": elapsed}))
            events.append(self._event("agent.completed", "info", request, {"progress": 100}))

            self._state = AgentExecutionState(
                agent_id=self._agent_id,
                agent_name=self._agent_name,
                framework=self._framework,
                status=AgentRuntimeStatus.COMPLETED,
                task_id=request.task_id,
                workflow_id=request.workflow_id,
                progress=100,
                started_at=started_at,
                completed_at=completed_at,
                execution_time=elapsed,
                token_usage=TokenUsage(
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    model_name=str(usage_raw.get("model_name", self._model_name)),
                ),
                estimated_cost=estimated_cost,
                cost_type=cost_type,
                pricing_source=pricing_source,
                pricing_config=pricing_config,
                output=result,
                logs=logs,
                events=events,
            )
            return self._state
        except Exception as exc:
            elapsed = round(time.perf_counter() - t0, 4)
            completed_at = datetime.now(timezone.utc)
            logs.append(self._log("ERROR", f"External agent failed: {exc}"))
            events.append(self._event("agent.failed", "error", request, {"error": str(exc)}))
            self._state = AgentExecutionState(
                agent_id=self._agent_id,
                agent_name=self._agent_name,
                framework=self._framework,
                status=AgentRuntimeStatus.FAILED,
                task_id=request.task_id,
                workflow_id=request.workflow_id,
                progress=self._state.progress,
                started_at=started_at,
                completed_at=completed_at,
                execution_time=elapsed,
                token_usage=TokenUsage(model_name=self._model_name),
                error_message=str(exc),
                logs=logs,
                events=events,
            )
            return self._state

    async def stop(self, task_id: str | None = None, reason: str | None = None) -> AgentExecutionState:
        self._stop_requested = True
        if self._state.status != AgentRuntimeStatus.STOPPED:
            previous_status = self._state.status
            self._state.status = AgentRuntimeStatus.STOPPED
            if self._state.completed_at is None:
                self._state.completed_at = datetime.now(timezone.utc)
            self._state.logs.append(
                self._log("WARNING", f"Stop requested{f': {reason}' if reason else '.'}")
            )
            self._state.events.append(
                self._event(
                    "agent.stopped",
                    "warning",
                    None,
                    {"task_id": task_id, "reason": reason, "previous_status": previous_status.value},
                )
            )
        return self._state

    async def get_status(self) -> AgentExecutionState:
        return self._state

    async def health_check(self) -> AgentHealthStatus:
        healthy = True
        details: dict[str, Any] = {"framework": self._framework.value}
        if self._health_probe is not None:
            try:
                res = self._health_probe()
                healthy = bool(await res if inspect.isawaitable(res) else res)
            except Exception as exc:
                healthy = False
                details["error"] = str(exc)
        return AgentHealthStatus(
            agent_id=self._agent_id,
            agent_name=self._agent_name,
            framework=self._framework,
            healthy=healthy,
            status=self._state.status,
            details=details,
        )
