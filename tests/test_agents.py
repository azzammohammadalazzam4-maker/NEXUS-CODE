"""Agent tests: planner parsing, scheduler ordering and the bounded tool loop."""

from __future__ import annotations

import pytest

from nexus.agents.base import AgentSpec, BaseAgent
from nexus.agents.planner import TaskPlanner
from nexus.agents.registry import AgentRegistry
from nexus.agents.scheduler import Scheduler
from nexus.shared.schemas import GenerationResult, ToolCall
from nexus.shared.types import AgentRole, ExecutionMode, TaskStatus
from nexus.tools.registry import ToolRuntime


class StubRouter:
    """A router stub that returns canned results in order (no network)."""

    def __init__(self, results: list[GenerationResult]) -> None:
        self.results = list(results)
        self.requests: list[object] = []

    async def generate(self, profile, build_request, **kwargs) -> GenerationResult:  # noqa: ANN001
        self.requests.append(profile)
        if not self.results:
            raise AssertionError("StubRouter ran out of canned results")
        return self.results.pop(0)


# --------------------------------------------------------------------------- #
# Planner
# --------------------------------------------------------------------------- #
async def test_planner_parses_valid_json_plan(runtime):
    plan_json = (
        '{"tasks":['
        '{"id":"t1","title":"Add feature","agent":"developer","category":"code_generation"},'
        '{"id":"t2","title":"Test it","agent":"tester","depends_on":["t1"]}'
        "]}"
    )
    stub = StubRouter([GenerationResult(text=plan_json, model="m", provider_id="p")])
    registry = AgentRegistry(stub, ToolRuntime(), db=runtime.db)
    plan = await TaskPlanner(registry).plan("add a feature")
    assert [t.id for t in plan.tasks] == ["t1", "t2"]
    assert plan.tasks[1].depends_on == ["t1"]
    assert plan.source == "planner-agent"


async def test_planner_falls_back_on_invalid_json(runtime):
    stub = StubRouter([GenerationResult(text="not json at all", model="m", provider_id="p")])
    registry = AgentRegistry(stub, ToolRuntime(), db=runtime.db)
    plan = await TaskPlanner(registry).plan("do the thing")
    assert len(plan.tasks) == 1
    assert plan.source.startswith("fallback")


async def test_planner_drops_dependencies_to_unknown_tasks(runtime):
    plan_json = '{"tasks":[{"id":"t1","title":"A","depends_on":["ghost"]}]}'
    stub = StubRouter([GenerationResult(text=plan_json, model="m", provider_id="p")])
    registry = AgentRegistry(stub, ToolRuntime(), db=runtime.db)
    plan = await TaskPlanner(registry).plan("goal")
    assert plan.tasks[0].depends_on == []


# --------------------------------------------------------------------------- #
# Scheduler
# --------------------------------------------------------------------------- #
async def test_scheduler_respects_dependencies(runtime):
    from nexus.agents.planner import PlannedTask, TaskPlan

    order: list[str] = []

    async def execute(task):
        order.append(task.id)
        from nexus.agents.scheduler import TaskOutcome

        return TaskOutcome(task=task, status=TaskStatus.SUCCEEDED)

    plan = TaskPlan(goal="g", tasks=[
        PlannedTask(id="t1", title="first"),
        PlannedTask(id="t2", title="second", depends_on=["t1"]),
    ])
    result = await Scheduler(concurrency=2).run(plan, execute)
    assert order == ["t1", "t2"]
    assert len(result.succeeded) == 2


async def test_scheduler_blocks_dependents_of_failures(runtime):
    from nexus.agents.planner import PlannedTask, TaskPlan
    from nexus.agents.scheduler import TaskOutcome

    async def execute(task):
        if task.id == "t1":
            return TaskOutcome(task=task, status=TaskStatus.FAILED, error="boom")
        return TaskOutcome(task=task, status=TaskStatus.SUCCEEDED)

    plan = TaskPlan(goal="g", tasks=[
        PlannedTask(id="t1", title="first"),
        PlannedTask(id="t2", title="second", depends_on=["t1"]),
    ])
    result = await Scheduler(concurrency=1).run(plan, execute)
    blocked = {o.task.id: o.status for o in result.outcomes}
    assert blocked["t1"] == TaskStatus.FAILED
    assert blocked["t2"] == TaskStatus.BLOCKED


async def test_scheduler_detects_cycles(runtime):
    from nexus.agents.planner import PlannedTask, TaskPlan
    from nexus.agents.scheduler import TaskOutcome

    async def execute(task):
        return TaskOutcome(task=task, status=TaskStatus.SUCCEEDED)

    plan = TaskPlan(goal="g", tasks=[
        PlannedTask(id="t1", title="a", depends_on=["t2"]),
        PlannedTask(id="t2", title="b", depends_on=["t1"]),
    ])
    result = await Scheduler(concurrency=2).run(plan, execute)
    assert all(o.status == TaskStatus.BLOCKED for o in result.outcomes)


# --------------------------------------------------------------------------- #
# Base agent tool loop
# --------------------------------------------------------------------------- #
async def test_base_agent_executes_a_tool_then_answers(tmp_path):
    (tmp_path / "a.txt").write_text("file contents", encoding="utf-8")
    tools = ToolRuntime(project_root=str(tmp_path), mode=ExecutionMode.TRUSTED)
    stub = StubRouter([
        GenerationResult(
            text="",
            tool_calls=[ToolCall(id="c1", name="read_file", arguments={"path": "a.txt"})],
            model="m", provider_id="p",
        ),
        GenerationResult(text="the file says: file contents", model="m", provider_id="p"),
    ])
    spec = AgentSpec(
        role=AgentRole.DEVELOPER, name="dev", description="reads files",
        system_prompt="You are a dev.", tool_names=["read_file"],
    )
    result = await BaseAgent(spec, stub, tools).run("read a.txt")
    assert result.tool_calls_made == 1
    assert "file contents" in result.output
    assert result.success is True


async def test_base_agent_stops_at_iteration_limit(tmp_path):
    tools = ToolRuntime(project_root=str(tmp_path), mode=ExecutionMode.TRUSTED)
    # Every response asks for another tool call: the loop must stop at the limit.
    stub = StubRouter([
        GenerationResult(text="", tool_calls=[ToolCall(id=f"c{i}", name="list_dir", arguments={"path": "."})],
                         model="m", provider_id="p")
        for i in range(5)
    ])
    spec = AgentSpec(role=AgentRole.DEVELOPER, name="dev", description="loops",
                     system_prompt="s", tool_names=["list_dir"])
    result = await BaseAgent(spec, stub, tools).run("loop", max_iterations=3)
    assert result.success is False
    assert result.iterations == 3
    assert any("iteration limit" in note for note in result.notes)
