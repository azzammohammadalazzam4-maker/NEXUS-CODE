"""Orchestrator: runs the NEXUS engineering loop.

understand -> plan -> route (agents) -> execute -> verify -> deliver.

The orchestrator coordinates agents, the scheduler, tools and verification, and
produces an honest execution report. It never marks a task verified unless a
verification check actually passed.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from nexus.agents.base import AgentResult
from nexus.agents.planner import TaskPlan, TaskPlanner
from nexus.agents.registry import AgentRegistry
from nexus.agents.scheduler import ScheduleResult, Scheduler, TaskOutcome
from nexus.core.db import json_dumps
from nexus.core.events import Event
from nexus.core.logging_setup import get_logger
from nexus.core.project import ProjectAnalyzer, ProjectInfo
from nexus.core.verification import VerificationEngine
from nexus.intelligence.resources import ResourceMonitor
from nexus.shared.types import ExecutionMode, RoutingMode, TaskStatus

log = get_logger("orchestrator")


@dataclass
class ExecutionReport:
    goal: str
    project_root: str
    plan: TaskPlan
    schedule: ScheduleResult
    project_info: ProjectInfo
    verification: dict
    models_used: list[str] = field(default_factory=list)
    duration_ms: float | None = None
    notes: list[str] = field(default_factory=list)
    started_at: str = ""
    finished_at: str = ""

    def to_dict(self) -> dict:
        return {
            "goal": self.goal,
            "project_root": self.project_root,
            "plan_source": self.plan.source,
            "tasks": [
                {
                    "id": o.task.id,
                    "title": o.task.title,
                    "agent": o.task.agent_role.value,
                    "status": o.status.value,
                    "error": o.error,
                    "tool_calls": getattr(o.result, "tool_calls_made", 0),
                    "model": getattr(o.result, "model", None),
                    "provider": getattr(o.result, "provider", None),
                    "output": (getattr(o.result, "output", "") or "")[:4000],
                }
                for o in self.schedule.outcomes
            ],
            "verification": self.verification,
            "models_used": self.models_used,
            "project": {
                "languages": self.project_info.languages,
                "frameworks": self.project_info.frameworks,
                "manifests": self.project_info.manifests,
                "entry_points": self.project_info.entry_points,
            },
            "duration_ms": self.duration_ms,
            "notes": self.notes,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "summary": self.summary_text(),
        }

    def summary_text(self) -> str:
        ok = len(self.schedule.succeeded)
        failed = len(self.schedule.failed)
        blocked = len(self.schedule.blocked)
        return (
            f"{ok} succeeded, {failed} failed, {blocked} blocked; "
            f"verification: {self.verification.get('passed', 0)} passed / "
            f"{self.verification.get('failed', 0)} failed / "
            f"{self.verification.get('not_verified', 0)} not verified."
        )


class Orchestrator:
    def __init__(self, runtime) -> None:
        self.runtime = runtime

    async def run_goal(
        self,
        goal: str,
        *,
        project_root: str | Path | None = None,
        routing_mode: RoutingMode | str | None = None,
        preferred_model: str | None = None,
        execution_mode: ExecutionMode | None = None,
        concurrency: int | None = None,
        verify_command: str | None = None,
        project_id: str | None = None,
    ) -> ExecutionReport:
        started = datetime.now(timezone.utc)
        t0 = time.perf_counter()
        root = Path(project_root or Path.cwd()).resolve()
        mode = execution_mode or self.runtime.settings.execution_mode
        self.runtime.publish("task.started", {"goal": goal, "root": str(root)})

        project_info = ProjectAnalyzer().analyze(root)
        context = project_info.summary()

        from nexus.tools.registry import ToolRuntime

        tools = ToolRuntime(project_root=str(root), mode=mode, db=self.runtime.db, events=self.runtime.events)

        concurrency = concurrency or ResourceMonitor().recommended_concurrency(
            configured=self.runtime.settings.agent_concurrency
        )
        agents = AgentRegistry(
            self.runtime.router, tools, db=self.runtime.db,
            events=self.runtime.events, project_id=project_id,
        )

        planner = TaskPlanner(agents)
        plan = await planner.plan(goal, context)
        self.runtime.publish("plan.created", {"tasks": len(plan.tasks), "source": plan.source})

        verify = VerificationEngine(db=self.runtime.db)

        async def execute(task) -> TaskOutcome:
            agent = agents.get(task.agent_role)
            if routing_mode:
                agent.spec.routing_mode = RoutingMode(routing_mode) if isinstance(routing_mode, str) else routing_mode
            if preferred_model:
                from nexus.shared.types import AgentModelPolicy

                agent.spec.model_policy = AgentModelPolicy.PINNED
                agent.spec.preferred_model = preferred_model
            prompt = (
                f"Overall goal:\n{goal}\n\n"
                f"Your task ({task.id}): {task.title}\n{task.description}"
            )
            self.runtime.publish(
                "agent.started",
                {"task": task.id, "agent": task.agent_role.value},
                task_id=task.id,
            )
            self._save_task(task, project_id, TaskStatus.RUNNING)
            try:
                result: AgentResult = await agent.run(prompt, context=context, task_id=task.id)
            except Exception as exc:  # noqa: BLE001
                self._save_task(task, project_id, TaskStatus.FAILED, error=str(exc))
                self.runtime.publish("agent.failed", {"task": task.id, "error": str(exc)}, task_id=task.id)
                return TaskOutcome(task=task, status=TaskStatus.FAILED, error=str(exc))
            status = TaskStatus.SUCCEEDED if result.success else TaskStatus.FAILED
            self._save_task(task, project_id, status)
            self._record_execution(task, result)
            self.runtime.publish(
                "agent.completed",
                {"task": task.id, "agent": task.agent_role.value, "model": result.model,
                 "tool_calls": result.tool_calls_made, "success": result.success},
                task_id=task.id,
            )
            return TaskOutcome(task=task, status=status, result=result, error=None if result.success else "agent reported failure")

        schedule = await Scheduler(concurrency=concurrency).run(plan, execute)

        # -- verification ------------------------------------------------- #
        verify.check_file_exists(root)
        if verify_command:
            await verify.run_command("verify_command", verify_command, cwd=root)
        else:
            verify.mark_not_verified(
                "verify_command",
                "No verification command was provided. Pass --verify to enable a real build/test check.",
            )

        models_used = sorted(
            {
                f"{getattr(o.result, 'provider', '?')}/{getattr(o.result, 'model', '?')}"
                for o in schedule.outcomes
                if getattr(o.result, "model", None)
            }
        )
        notes: list[str] = []
        if plan.source.startswith("fallback"):
            notes.append(f"Planner fell back to a single task: {plan.source}.")

        report = ExecutionReport(
            goal=goal,
            project_root=str(root),
            plan=plan,
            schedule=schedule,
            project_info=project_info,
            verification=verify.summarize(),
            models_used=models_used,
            duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            notes=notes,
            started_at=started.isoformat(),
            finished_at=datetime.now(timezone.utc).isoformat(),
        )
        self.runtime.publish("task.completed", {"goal": goal, "summary": report.summary_text()})
        return report

    # -- persistence helpers ---------------------------------------------- #
    def _save_task(self, task, project_id: str | None, status: TaskStatus, *, error: str | None = None) -> None:
        now = datetime.now(timezone.utc).isoformat()
        existing = self.runtime.db.query_one("SELECT id FROM tasks WHERE id = ?", (task.id,))
        payload = json_dumps({"depends_on": task.depends_on, "error": error})
        if existing:
            self.runtime.db.execute(
                "UPDATE tasks SET status = ?, result_json = ?, updated_at = ? WHERE id = ?",
                (status.value, payload, now, task.id),
            )
            return
        self.runtime.db.execute(
            """INSERT INTO tasks
               (id, project_id, session_id, parent_id, title, description, category, status,
                agent_role, depends_on_json, result_json, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                task.id, project_id, None, None, task.title, task.description,
                task.category.value, status.value, task.agent_role.value,
                json_dumps(task.depends_on), payload, now, now,
            ),
        )

    def _record_execution(self, task, result: AgentResult) -> None:
        import uuid

        now = datetime.now(timezone.utc).isoformat()
        self.runtime.db.execute(
            """INSERT INTO agent_executions
               (id, task_id, agent_name, model, status, started_at, finished_at, output, error, metadata_json)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                str(uuid.uuid4()), task.id, result.agent,
                f"{result.provider}/{result.model}" if result.model else None,
                "succeeded" if result.success else "failed", now, now,
                (result.output or "")[:4000], None,
                json_dumps({
                    "iterations": result.iterations,
                    "tool_calls": result.tool_calls_made,
                    "notes": result.notes,
                }),
            ),
        )
