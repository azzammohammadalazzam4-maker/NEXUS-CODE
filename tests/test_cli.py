"""CLI tests using Typer's in-process runner.

The CLI is a thin translation layer over the engine, so these tests drive real
commands against the isolated temp home and the offline FakeAdapter provider.
"""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from nexus import __version__
from nexus.apps.cli.main import app

runner = CliRunner()

_PLAN_JSON = '{"tasks":[{"id":"t1","title":"Implement","agent":"developer","category":"code_generation"}]}'


# --------------------------------------------------------------------------- #
# Meta
# --------------------------------------------------------------------------- #
def test_version_command(runtime):
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_doctor_runs_and_reports_home(runtime):
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0
    assert "NEXUS doctor" in result.output


# --------------------------------------------------------------------------- #
# Providers
# --------------------------------------------------------------------------- #
def test_providers_add_list_and_remove(runtime):
    added = runner.invoke(
        app, ["providers", "add", "local-ollama", "--type", "ollama", "--json"]
    )
    assert added.exit_code == 0, added.output

    listed = runner.invoke(app, ["providers", "list", "--json"])
    assert listed.exit_code == 0
    payload = json.loads(listed.output)
    assert any(p["id"] == "local-ollama" for p in payload)
    assert payload[0]["is_local"] is True

    disabled = runner.invoke(app, ["providers", "disable", "local-ollama"])
    assert disabled.exit_code == 0
    assert "Disabled" in disabled.output

    enabled = runner.invoke(app, ["providers", "enable", "local-ollama"])
    assert enabled.exit_code == 0

    removed = runner.invoke(app, ["providers", "remove", "local-ollama", "--yes"])
    assert removed.exit_code == 0
    assert "Removed" in removed.output


def test_providers_add_remote_requires_and_stores_key(runtime):
    result = runner.invoke(
        app,
        [
            "providers", "add", "cloud", "--type", "custom_openai",
            "--base-url", "https://api.example.com/v1", "--api-key", "sk-test",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "never written to the database" in result.output


def test_providers_add_rejects_unknown_type(runtime):
    result = runner.invoke(app, ["providers", "add", "x", "--type", "bogus"])
    assert result.exit_code == 2


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #
def test_models_list_empty_message(runtime):
    result = runner.invoke(app, ["models", "list"])
    assert result.exit_code == 0
    assert "No models registered" in result.output


# --------------------------------------------------------------------------- #
# Agents
# --------------------------------------------------------------------------- #
def test_agents_list_shows_all_nine(runtime):
    result = runner.invoke(app, ["agents", "list", "--json"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert len(payload) == 9


def test_agents_set_model(runtime):
    result = runner.invoke(app, ["agents", "set-model", "developer", "--policy", "pinned", "--model", "fake/fake-1"])
    assert result.exit_code == 0
    assert "pinned" in result.output


# --------------------------------------------------------------------------- #
# Memory
# --------------------------------------------------------------------------- #
def test_memory_remember_list_search_forget(runtime):
    assert runner.invoke(
        app, ["memory", "remember", "--project", "p", "--category", "convention", "--key", "lang", "--value", "python"]
    ).exit_code == 0

    listed = runner.invoke(app, ["memory", "list", "--project", "p"])
    assert listed.exit_code == 0
    assert "python" in listed.output

    found = runner.invoke(app, ["memory", "search", "py", "--project", "p"])
    assert found.exit_code == 0
    assert "python" in found.output

    missing = runner.invoke(app, ["memory", "search", "zzz", "--project", "p"])
    assert "No matches" in missing.output

    forgotten = runner.invoke(app, ["memory", "forget", "--project", "p", "--key", "lang"])
    assert forgotten.exit_code == 0
    assert "Removed" in forgotten.output


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
def test_config_set_and_get_round_trip(runtime):
    set_result = runner.invoke(app, ["config", "set", "telemetry_enabled", "true"])
    assert set_result.exit_code == 0
    get_result = runner.invoke(app, ["config", "get", "telemetry_enabled"])
    assert get_result.exit_code == 0
    assert "true" in get_result.output


def test_config_show_reports_execution_mode(runtime):
    result = runner.invoke(app, ["config", "show"])
    assert result.exit_code == 0
    assert "execution_mode" in result.output


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #
def test_run_command_executes_a_goal(runtime, register_provider, tmp_path: Path):
    register_provider(text=_PLAN_JSON)
    result = runner.invoke(
        app,
        ["run", "build a thing", "--project", str(tmp_path), "--verify", "echo ok"],
    )
    assert result.exit_code == 0, result.output
    assert "succeeded" in result.output


def test_run_rejects_unknown_routing_mode(runtime):
    result = runner.invoke(app, ["run", "goal", "--mode", "nonsense"])
    assert result.exit_code == 2
