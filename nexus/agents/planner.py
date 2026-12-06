"""Planner: turns a goal into a dependency-aware task plan.

Uses the Planner Agent to produce a structured plan, and falls back to a simple
single-task plan if the model output cannot be parsed as valid JSON.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from nexus.agents.registry import AgentRegistry
from nexus.core.logging_setup import get_logger
from nexus.shared.types import AgentRole, TaskCategory

log = get_logger("planner")

_JSON_BLOCK = re.compile(r"\{[\s\S]*\}")


@dataclass
class PlannedTask:
    id: str
    title: str
    description: str = ""
    category: TaskCategory = TaskCategory.GENERAL
    depends_on: list[str] = field(default_factory=list)
    agent_role: AgentRole = AgentRole.DEVELOPER


@dataclass
class TaskPlan:
    goal: str
    tasks: list[PlannedTask]
    source: str = "planner-agent"
    raw: str = ""


class TaskPlanner:
    def __init__(self, agents: AgentRegistry) -> None:
        self.agents = agents

    async def plan(self, goal: str, project_context: str = "") -> TaskPlan:
        agent = self.agents.get(AgentRole.PLANNER)
        prompt = f"Goal:\n{goal}\n\nCreate the task plan as strict JSON."
        try:
            result = await agent.run(prompt, context=project_context, max_iterations=2)
        except Exception as exc:  # noqa: BLE001 - planning must never hard-fail the run
            log.warning("Planner agent failed (%s); using fallback plan.", exc)
            return self._fallback(goal, reason=str(exc))
        parsed = self._parse(result.output, goal)
        if parsed is not None:
            return parsed
        return self._fallback(goal, reason="planner output was not valid JSON")

    def _parse(self, text: str, goal: str) -> TaskPlan | None:
        match = _JSON_BLOCK.search(text or "")
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
        raw_tasks = data.get("tasks")
        if not isinstance(raw_tasks, list) or not raw_tasks:
            return None
        tasks: list[PlannedTask] = []
        known_ids: set[str] = set()
        for index, item in enumerate(raw_tasks, 1):
            if not isinstance(item, dict):
                continue
            task_id = str(item.get("id") or f"t{index}")
            if task_id in known_ids:
                task_id = f"{task_id}_{index}"
            known_ids.add(task_id)
            try:
                category = TaskCategory(item.get("category", "general"))
            except ValueError:
                category = TaskCategory.GENERAL
            try:
                role = AgentRole(item.get("agent", "developer"))
            except ValueError:
                role = AgentRole.DEVELOPER
            deps = [d for d in item.get("depends_on", []) if isinstance(d, str)]
            tasks.append(
                PlannedTask(
                    id=task_id,
                    title=str(item.get("title") or f"Task {index}"),
                    description=str(item.get("description") or ""),
                    category=category,
                    depends_on=deps,
                    agent_role=role,
                )
            )
        # Drop dependencies that do not reference a known task id.
        for task in tasks:
            task.depends_on = [d for d in task.depends_on if d in known_ids and d != task.id]
        if not tasks:
            return None
        return TaskPlan(goal=goal, tasks=tasks, source="planner-agent", raw=text)

    def _fallback(self, goal: str, *, reason: str) -> TaskPlan:
        return TaskPlan(
            goal=goal,
            tasks=[
                PlannedTask(
                    id="t1",
                    title="Implement the requested change",
                    description=goal,
                    category=TaskCategory.CODE_GENERATION,
                    agent_role=AgentRole.DEVELOPER,
                )
            ],
            source=f"fallback ({reason})",
        )
