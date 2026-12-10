"""Asynchronous dependency-aware parallel task scheduler for workflow DAGs."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import networkx as nx

from app.orchestration.dependency_manager import DependencyManager

StageExecutor = Callable[[str], Awaitable[str]]
BlockedCallback = Callable[[list[str]], Awaitable[None]]
WaveCallback = Callable[[dict[str, str]], Awaitable[None]]


@dataclass
class ScheduleResult:
    """Summary returned after a workflow scheduling pass completes or halts."""

    final_statuses: dict[str, str]
    executed_stages: list[str] = field(default_factory=list)
    failed_stages: list[str] = field(default_factory=list)
    blocked_stages: list[str] = field(default_factory=list)
    parallel_waves: list[list[str]] = field(default_factory=list)
    halted_reason: str | None = None


class TaskScheduler:
    """Schedules ready DAG stages concurrently while enforcing upstream prerequisites."""

    def __init__(
        self,
        dependency_manager: DependencyManager | None = None,
        *,
        max_concurrency: int = 4,
    ) -> None:
        self.dependency_manager = dependency_manager or DependencyManager()
        self.max_concurrency = max(1, max_concurrency)

    async def schedule(
        self,
        graph: nx.DiGraph,
        initial_statuses: dict[str, str],
        execute_stage: StageExecutor,
        *,
        on_stages_blocked: BlockedCallback | None = None,
        on_wave_completed: WaveCallback | None = None,
        pause_event: asyncio.Event | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> ScheduleResult:
        """Execute all runnable DAG stages in parallel waves until completion, failure, pause, or cancel."""
        statuses = dict(initial_statuses)
        executed: list[str] = []
        failed: list[str] = []
        waves: list[list[str]] = []
        semaphore = asyncio.Semaphore(self.max_concurrency)
        halted_reason: str | None = None

        async def _run_bounded(stage_key: str) -> tuple[str, str]:
            async with semaphore:
                outcome = await execute_stage(stage_key)
                return stage_key, outcome

        while True:
            if cancel_event is not None and cancel_event.is_set():
                halted_reason = "cancelled"
                break
            if pause_event is not None and pause_event.is_set():
                halted_reason = "paused"
                break

            newly_blocked = sorted(
                k
                for k in self.dependency_manager.compute_blocked_stages(graph, statuses)
                if statuses.get(k) != "blocked"
            )
            if newly_blocked:
                for k in newly_blocked:
                    statuses[k] = "blocked"
                if on_stages_blocked is not None:
                    await on_stages_blocked(newly_blocked)

            ready = self.dependency_manager.get_ready_stages(graph, statuses)
            if not ready:
                break

            waves.append(list(ready))
            for stage_key in ready:
                statuses[stage_key] = "running"

            results = await asyncio.gather(*(_run_bounded(k) for k in ready))
            wave_outcomes: dict[str, str] = {}
            for stage_key, outcome in results:
                statuses[stage_key] = outcome
                wave_outcomes[stage_key] = outcome
                executed.append(stage_key)
                if outcome == "failed":
                    failed.append(stage_key)

            if on_wave_completed is not None:
                await on_wave_completed(wave_outcomes)

            # Recompute blocked stages immediately after wave finishes
            post_blocked = sorted(
                k
                for k in self.dependency_manager.compute_blocked_stages(graph, statuses)
                if statuses.get(k) != "blocked"
            )
            if post_blocked:
                for k in post_blocked:
                    statuses[k] = "blocked"
                if on_stages_blocked is not None:
                    await on_stages_blocked(post_blocked)

        all_blocked = sorted(
            k for k, st in statuses.items() if st == "blocked"
        )
        if halted_reason is None and failed:
            halted_reason = "failed"

        return ScheduleResult(
            final_statuses=statuses,
            executed_stages=executed,
            failed_stages=failed,
            blocked_stages=all_blocked,
            parallel_waves=waves,
            halted_reason=halted_reason,
        )
