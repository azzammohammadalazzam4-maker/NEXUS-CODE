"""End-to-end orchestrator tests.

These exercise the full engineering loop (understand -> plan -> route -> execute
-> verify -> report) against the deterministic offline :class:`FakeAdapter`
registered by the ``register_provider`` fixture, so no network is used.
"""

from __future__ import annotations

from pathlib import Path

from nexus.agents.orchestrator import Orchestrator

_PLAN_JSON = (
    '{"tasks":['
    '{"id":"t1","title":"Implement","agent":"developer","category":"code_generation"},'
    '{"id":"t2","title":"Test it","agent":"tester","depends_on":["t1"]}'
    "]}"
)


async def test_orchestrator_runs_goal_end_to_end(runtime, register_provider, tmp_path: Path):
    register_provider(text=_PLAN_JSON)

    report = await Orchestrator(runtime).run_goal(
        "add a feature",
        project_root=tmp_path,
        verify_command="echo ok",
    )

    assert report.plan.source == "planner-agent"
    assert {o.task.id for o in report.schedule.outcomes} == {"t1", "t2"}
    assert len(report.schedule.succeeded) == 2
    assert report.models_used == ["fake/fake-1"]
    assert report.verification["passed"] >= 2
    assert report.duration_ms is not None


async def test_orchestrator_marks_not_verified_without_command(runtime, register_provider, tmp_path: Path):
    register_provider(text=_PLAN_JSON)

    report = await Orchestrator(runtime).run_goal("goal", project_root=tmp_path)

    assert report.verification["not_verified"] >= 1
    assert report.verification["passed"] >= 1  # project-root existence check


async def test_orchestrator_persists_tasks_and_executions(runtime, register_provider, tmp_path: Path):
    register_provider(text=_PLAN_JSON)

    await Orchestrator(runtime).run_goal("goal", project_root=tmp_path, verify_command="echo ok")

    tasks = runtime.db.query("SELECT * FROM tasks")
    executions = runtime.db.query("SELECT * FROM agent_executions")
    assert len(tasks) >= 2
    assert len(executions) >= 2
    assert {row["status"] for row in executions} == {"succeeded"}


async def test_orchestrator_falls_back_to_single_task_on_bad_plan(runtime, register_provider, tmp_path: Path):
    register_provider(text="this is not json")

    report = await Orchestrator(runtime).run_goal("goal", project_root=tmp_path)

    assert report.plan.source.startswith("fallback")
    assert len(report.schedule.outcomes) == 1
    assert any("fallback" in note for note in report.notes)


async def test_orchestrator_report_serializes_to_dict(runtime, register_provider, tmp_path: Path):
    register_provider(text=_PLAN_JSON)

    report = await Orchestrator(runtime).run_goal("goal", project_root=tmp_path, verify_command="echo ok")
    payload = report.to_dict()

    assert payload["goal"] == "goal"
    assert payload["plan_source"] == "planner-agent"
    assert len(payload["tasks"]) == 2
    assert payload["tasks"][0]["agent"] == "developer"
    assert "summary" in payload
