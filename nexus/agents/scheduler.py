"""Dependency-aware task scheduler.

Runs ready tasks with bounded concurrency, respecting ``depends_on`` edges.
Failed tasks block their dependents (which are marked blocked, not silently
skipped). Cycles are detected and reported rather than looping forever.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from nexus.agents.planner import PlannedTask, TaskPlan
from nexus.core.logging_setup import get_logger
from nexus.shared.types import TaskStatus

log = get_logger("scheduler")


@dataclass
class TaskOutcome:
    task: PlannedTask
    status: TaskStatus
    result: object | None = None
    error: str | None = None


@dataclass
class ScheduleResult:
    outcomes: list[TaskOutcome] = field(default_factory=list)

    @property
    def succeeded(self) -> list[TaskOutcome]:
        return [o for o in self.outcomes if o.status == TaskStatus.SUCCEEDED]

    @property
    def failed(self) -> list[TaskOutcome]:
        return [o for o in self.outcomes if o.status == TaskStatus.FAILED]

    @property
    def blocked(self) -> list[TaskOutcome]:
        return [o for o in self.outcomes if o.status == TaskStatus.BLOCKED]


Executor = Callable[[PlannedTask], Awaitable[TaskOutcome]]


class Scheduler:
    def __init__(self, *, concurrency: int = 2) -> None:
        self.concurrency = max(1, concurrency)

    async def run(self, plan: TaskPlan, executor: Executor) -> ScheduleResult:
        result = ScheduleResult()
        by_id = {t.id: t for t in plan.tasks}
        done: dict[str, TaskStatus] = {}
        semaphore = asyncio.Semaphore(self.concurrency)

        async def run_one(task: PlannedTask) -> TaskOutcome:
            async with semaphore:
                try:
                    return await executor(task)
                except Exception as exc:  # noqa: BLE001
                    log.warning("Task %s raised: %s", task.id, exc)
                    return TaskOutcome(task=task, status=TaskStatus.FAILED, error=str(exc))

        pending = list(plan.tasks)
        while pending:
            ready = [
                t for t in pending
                if all(done.get(dep) == TaskStatus.SUCCEEDED for dep in t.depends_on)
                and not any(done.get(dep) in (TaskStatus.FAILED, TaskStatus.BLOCKED, TaskStatus.CANCELLED) for dep in t.depends_on)
            ]
            if not ready:
                # Either a cycle or everything is blocked by failures.
                for task in pending:
                    blocked_by = [d for d in task.depends_on if done.get(d) in (TaskStatus.FAILED, TaskStatus.BLOCKED)]
                    outcome = TaskOutcome(
                        task=task,
                        status=TaskStatus.BLOCKED,
                        error=(
                            f"Blocked by {blocked_by}" if blocked_by
                            else "Unresolvable dependency graph (possible cycle)."
                        ),
                    )
                    result.outcomes.append(outcome)
                    done[task.id] = TaskStatus.BLOCKED
                pending = []
                break

            outcomes = await asyncio.gather(*(run_one(t) for t in ready))
            for task, outcome in zip(ready, outcomes):
                result.outcomes.append(outcome)
                done[task.id] = outcome.status
                pending.remove(task)
        return result
