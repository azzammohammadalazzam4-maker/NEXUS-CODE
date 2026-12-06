"""NEXUS CODE command-line interface.

Entry point declared as ``nexus = "nexus.apps.cli.main:app"``. Every command is a
thin translation layer over the engine (``nexus.core`` and friends): it validates
input, calls the engine, and renders honest output. Nothing is mocked here — the
CLI talks to whatever providers the user actually configured.
"""

from __future__ import annotations

import asyncio
import json
import platform
import sys
from pathlib import Path
from typing import Optional

import typer
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from nexus import __version__
from nexus.core.config import get_settings, paths, set_home
from nexus.core.logging_setup import setup_logging
from nexus.core.runtime import get_runtime
from nexus.providers.manager import ProviderManager
from nexus.shared.errors import NexusError
from nexus.shared.types import ConnectionStatus, ProviderType, RoutingMode

console = Console()
err_console = Console(stderr=True)

app = typer.Typer(
    name="nexus",
    help="NEXUS CODE — autonomous AI software engineering platform (BYOK, multi-provider).",
    no_args_is_help=True,
    add_completion=False,
)
providers_app = typer.Typer(help="Manage model providers (BYOK).", no_args_is_help=True)
models_app = typer.Typer(help="Inspect and configure the model registry.", no_args_is_help=True)
agents_app = typer.Typer(help="Inspect agents and their model preferences.", no_args_is_help=True)
memory_app = typer.Typer(help="Project-scoped memory.", no_args_is_help=True)
usage_app = typer.Typer(help="Usage and cost reporting.", no_args_is_help=True)
config_app = typer.Typer(help="Read and write settings.", no_args_is_help=True)

app.add_typer(providers_app, name="providers")
app.add_typer(models_app, name="models")
app.add_typer(agents_app, name="agents")
app.add_typer(memory_app, name="memory")
app.add_typer(usage_app, name="usage")
app.add_typer(config_app, name="config")

_STATUS_STYLE = {
    ConnectionStatus.CONNECTED.value: "green",
    ConnectionStatus.UNTESTED.value: "yellow",
    ConnectionStatus.AUTH_FAILED.value: "red",
    ConnectionStatus.INVALID_ENDPOINT.value: "red",
    ConnectionStatus.MODEL_NOT_FOUND.value: "red",
    ConnectionStatus.RATE_LIMITED.value: "yellow",
    ConnectionStatus.NETWORK_ERROR.value: "red",
    ConnectionStatus.TIMEOUT.value: "red",
}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
@app.callback()
def _main(
    home: Optional[str] = typer.Option(None, "--home", help="Override NEXUS_HOME (state directory)."),
    log_level: Optional[str] = typer.Option(None, "--log-level", help="DEBUG/INFO/WARNING/ERROR."),
) -> None:
    """Global options applied before any subcommand runs."""
    if home:
        set_home(home)
    setup_logging(log_level)


def _runtime():
    return get_runtime()


def _manager() -> ProviderManager:
    rt = _runtime()
    return ProviderManager(rt.provider_store, rt.registry)


def _handle(exc: Exception) -> None:
    if isinstance(exc, NexusError):
        err_console.print(f"[red]Error ({exc.code}):[/red] {exc.message}")
        if exc.details:
            err_console.print(json.dumps(exc.details, indent=2, default=str))
    else:  # noqa: BLE001 - last-resort reporting
        err_console.print(f"[red]Unexpected error:[/red] {exc}")
    raise typer.Exit(code=1)


def _run(coro):
    return asyncio.run(coro)


def _blank(value) -> str:
    return "—" if value in (None, "") else str(value)


# --------------------------------------------------------------------------- #
# version / doctor
# --------------------------------------------------------------------------- #
@app.command()
def version() -> None:
    """Print the NEXUS CODE version."""
    console.print(f"NEXUS CODE [bold]{__version__}[/bold]")


@app.command()
def doctor() -> None:
    """Diagnose the environment: interpreter, storage, credential backend."""
    rt = _runtime()
    checks: list[tuple[str, bool, str]] = []

    py_ok = sys.version_info >= (3, 11)
    checks.append(("python", py_ok, platform.python_version()))

    from nexus.security.secrets import backend_warning, get_secret_store

    store = get_secret_store()
    secure = store.is_secure()
    checks.append(("credential-store", secure, store.backend_name()))
    if backend_warning():
        checks.append(("credential-store-warning", False, backend_warning()))

    healthy, detail = rt.db.healthy()
    checks.append(("database", healthy, f"{rt.db.path} ({detail})"))

    from nexus.intelligence.resources import ResourceMonitor

    snap = ResourceMonitor().snapshot()
    cpu = f"{snap.cpu_percent:.0f}%" if snap.cpu_percent is not None else "unknown"
    checks.append(("cpu", True, cpu))
    mem_pct = snap.ram_used_percent
    mem = f"{mem_pct:.0f}% used" if mem_pct is not None else "unknown"
    checks.append(("memory", True, mem))
    gpu = snap.gpu_name if snap.gpu_available else "not detected"
    checks.append(("gpu", True, gpu))

    providers = rt.provider_store.list()
    models = rt.registry.list()
    checks.append(("providers", len(providers) > 0, f"{len(providers)} configured"))
    checks.append(("models", len(models) > 0, f"{len(models)} registered"))

    table = Table(title="NEXUS doctor", box=box.SIMPLE_HEAVY, show_lines=False)
    table.add_column("check", style="cyan", no_wrap=True)
    table.add_column("status")
    table.add_column("detail", overflow="fold")
    for name, ok, detail in checks:
        table.add_row(name, "[green]ok[/green]" if ok else "[red]warn[/red]", detail)
    console.print(table)
    console.print(f"home: {paths().home}")
    console.print(f"settings: execution_mode={get_settings().execution_mode.value}, "
                  f"routing={get_settings().default_routing_mode}, "
                  f"local_only={get_settings().local_only}")


# --------------------------------------------------------------------------- #
# providers
# --------------------------------------------------------------------------- #
@providers_app.command("add")
def providers_add(
    provider_id: str = typer.Argument(..., help="Unique id, e.g. 'openai' or 'local-llama'."),
    provider_type: str = typer.Option(..., "--type", "-t", help="openai|anthropic|google|ollama|llama_cpp|custom_openai"),
    name: Optional[str] = typer.Option(None, "--name", help="Human-readable name."),
    base_url: Optional[str] = typer.Option(None, "--base-url", help="Override the API base URL."),
    api_key: Optional[str] = typer.Option(None, "--api-key", help="API key (stored in the OS credential store; never persisted)."),
    default_model: Optional[str] = typer.Option(None, "--default-model"),
    local: bool = typer.Option(False, "--local", help="Treat this provider as local (enables localhost endpoints)."),
    timeout: float = typer.Option(60.0, "--timeout", help="Request timeout in seconds."),
    fallback: Optional[list[str]] = typer.Option(None, "--fallback", help="Provider id to try if this one fails (repeatable)."),
    capability: Optional[list[str]] = typer.Option(None, "--capability", help="Declared capability (repeatable)."),
    json_out: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Register a provider. Secrets go to the OS credential store, never to disk."""
    try:
        if provider_type not in {t.value for t in ProviderType}:
            err_console.print(f"[red]Unknown provider type '{provider_type}'.[/red] "
                              f"Valid: {', '.join(t.value for t in ProviderType)}")
            raise typer.Exit(code=2)
        if api_key is None and provider_type not in (ProviderType.OLLAMA.value, ProviderType.LLAMA_CPP.value, ) and not local:
            if sys.stdin.isatty():
                api_key = typer.prompt("API key", hide_input=True, default="", show_default=False) or None
        cfg = _manager().add_provider(
            provider_id=provider_id,
            name=name or provider_id,
            provider_type=provider_type,
            base_url=base_url,
            api_key=api_key,
            default_model=default_model,
            is_local=local or provider_type in (ProviderType.OLLAMA.value, ProviderType.LLAMA_CPP.value),
            timeout=timeout,
            declared_capabilities=capability,
            fallback_provider_ids=fallback,
        )
    except typer.Exit:
        raise
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    if json_out:
        console.print_json(json.dumps(cfg.model_dump(mode="json"), default=str))
        return
    console.print(f"[green]Registered provider[/green] '{cfg.id}' ({cfg.provider_type.value}).")
    if api_key:
        console.print("API key stored securely (never written to the database or logs).")
    console.print("Next: `nexus providers test %s` then `nexus models refresh %s`." % (cfg.id, cfg.id))


@providers_app.command("list")
def providers_list(json_out: bool = typer.Option(False, "--json")) -> None:
    """List configured providers."""
    try:
        providers = _runtime().provider_store.list()
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    if json_out:
        console.print_json(json.dumps([p.model_dump(mode="json") for p in providers], default=str))
        return
    if not providers:
        console.print("No providers configured. Add one with `nexus providers add ...`.")
        return
    table = Table(title="Providers", box=box.SIMPLE_HEAVY)
    table.add_column("id", style="cyan", no_wrap=True)
    table.add_column("type")
    table.add_column("name")
    table.add_column("local")
    table.add_column("enabled")
    table.add_column("default model", overflow="fold")
    table.add_column("base url", overflow="fold")
    for p in providers:
        table.add_row(
            p.id, p.provider_type.value, p.name,
            "[green]yes[/green]" if p.is_local else "no",
            "[green]yes[/green]" if p.enabled else "[red]no[/red]",
            _blank(p.default_model), _blank(p.base_url),
        )
    console.print(table)


@providers_app.command("test")
def providers_test(
    provider_id: str = typer.Argument(...),
    model: Optional[str] = typer.Option(None, "--model", help="Specific model to send a minimal request to."),
) -> None:
    """Send a real minimal request to verify connectivity (never faked)."""
    try:
        result = _run(_manager().test_connection(provider_id, model))
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    style = _STATUS_STYLE.get(result.status.value, "white")
    console.print(f"[{style}]{result.status.value}[/{style}] — {result.message}")
    if result.latency_ms is not None:
        console.print(f"latency: {result.latency_ms:.0f} ms")
    if result.status != ConnectionStatus.CONNECTED:
        raise typer.Exit(code=1)


@providers_app.command("enable")
def providers_enable(provider_id: str = typer.Argument(...)) -> None:
    """Enable a provider."""
    try:
        _runtime().provider_store.set_enabled(provider_id, True)
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    console.print(f"[green]Enabled[/green] '{provider_id}'.")


@providers_app.command("disable")
def providers_disable(provider_id: str = typer.Argument(...)) -> None:
    """Disable a provider (kept in config, excluded from routing)."""
    try:
        _runtime().provider_store.set_enabled(provider_id, False)
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    console.print(f"[yellow]Disabled[/yellow] '{provider_id}'.")


@providers_app.command("remove")
def providers_remove(
    provider_id: str = typer.Argument(...),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
) -> None:
    """Remove a provider, its models and its stored credential."""
    try:
        if not yes and not typer.confirm(f"Remove provider '{provider_id}'?"):
            raise typer.Exit(code=0)
        removed = _run(_remove_provider(provider_id))
    except typer.Exit:
        raise
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    console.print(f"[green]Removed[/green] '{provider_id}'." if removed else "Provider not found.")


async def _remove_provider(provider_id: str) -> bool:
    rt = _runtime()
    rt.registry.db.execute("DELETE FROM model_configurations WHERE provider_id = ?", (provider_id,))
    return rt.provider_store.delete(provider_id)


# --------------------------------------------------------------------------- #
# models
# --------------------------------------------------------------------------- #
@models_app.command("list")
def models_list(
    provider_id: Optional[str] = typer.Option(None, "--provider", help="Filter by provider id."),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """List registered models with their capabilities."""
    try:
        models = _runtime().registry.list(provider_id)
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    if json_out:
        console.print_json(json.dumps([m.model_dump(mode="json") for m in models], default=str))
        return
    if not models:
        console.print("No models registered. Configure a provider then run `nexus models refresh <provider>`.")
        return
    table = Table(title="Models", box=box.SIMPLE_HEAVY)
    table.add_column("provider", style="cyan", no_wrap=True)
    table.add_column("model", no_wrap=True)
    table.add_column("ctx", no_wrap=True)
    table.add_column("local")
    table.add_column("caps", overflow="fold")
    for m in models:
        caps = ", ".join(sorted(c.value for c in m.capabilities)) or "—"
        table.add_row(
            m.provider_id, m.model_id, _blank(m.context_window),
            "yes" if m.is_local else "no", caps,
        )
    console.print(table)


@models_app.command("refresh")
def models_refresh(provider_id: str = typer.Argument(...)) -> None:
    """Discover models from a live provider and persist them."""
    try:
        models = _run(_manager().refresh_models(provider_id))
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    console.print(f"[green]Refreshed[/green] {len(models)} model(s) for '{provider_id}'.")


@models_app.command("set-default")
def models_set_default(
    provider_id: str = typer.Argument(...),
    model_id: str = typer.Argument(...),
) -> None:
    """Set a provider's default model."""
    try:
        _runtime().registry.set_default_model(provider_id, model_id)
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    console.print(f"[green]Default model for '{provider_id}' set to '{model_id}'.[/green]")


@models_app.command("prefer")
def models_prefer(
    ref: str = typer.Argument(..., help="provider/model, or provider model"),
    off: bool = typer.Option(False, "--off", help="Clear the preference."),
) -> None:
    """Mark a model as user-preferred (biases routing without pinning)."""
    try:
        provider_id, model_id = _split_ref(ref)
        _runtime().registry.set_preferred(provider_id, model_id, not off)
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    console.print(("Cleared preference for " if off else "Marked preferred: ") + ref)


@models_app.command("set")
def models_set(
    ref: str = typer.Argument(..., help="provider/model"),
    context_window: Optional[int] = typer.Option(None, "--context-window"),
    input_price: Optional[float] = typer.Option(None, "--input-price", help="USD per 1k input tokens."),
    output_price: Optional[float] = typer.Option(None, "--output-price", help="USD per 1k output tokens."),
) -> None:
    """Set user-declared metadata (pricing/context) for a model."""
    try:
        provider_id, model_id = _split_ref(ref)
        _runtime().registry.set_metadata(
            provider_id, model_id,
            context_window=context_window,
            input_price_per_1k=input_price,
            output_price_per_1k=output_price,
        )
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    console.print(f"[green]Updated metadata for {ref}.[/green]")


def _split_ref(ref: str) -> tuple[str, str]:
    if "/" in ref:
        provider_id, model_id = ref.split("/", 1)
        return provider_id, model_id
    parts = ref.split()
    if len(parts) == 2:
        return parts[0], parts[1]
    raise NexusError(f"Expected 'provider/model', got '{ref}'.")


# --------------------------------------------------------------------------- #
# agents
# --------------------------------------------------------------------------- #
@agents_app.command("list")
def agents_list(json_out: bool = typer.Option(False, "--json")) -> None:
    """List the nine specialized agents and their model policies."""
    from nexus.agents.specialized import AGENT_SPECS

    prefs = {}
    try:
        rt = _runtime()
        from nexus.tools.registry import ToolRuntime
        from nexus.agents.registry import AgentRegistry

        reg = AgentRegistry(rt.router, ToolRuntime(), db=rt.db)
        prefs = reg.get_preferences()
    except Exception:  # noqa: BLE001
        prefs = {}
    if json_out:
        console.print_json(json.dumps(
            {
                role.value: {
                    "name": spec.name,
                    "description": spec.description,
                    "category": spec.category.value,
                    "tools": spec.tool_names,
                    "policy": prefs.get(role.value, {}).get("policy", "automatic"),
                    "model": prefs.get(role.value, {}).get("model"),
                }
                for role, spec in AGENT_SPECS.items()
            },
            default=str,
        ))
        return
    table = Table(title="Agents", box=box.SIMPLE_HEAVY)
    table.add_column("role", style="cyan", no_wrap=True)
    table.add_column("category")
    table.add_column("policy")
    table.add_column("model", overflow="fold")
    for role, spec in AGENT_SPECS.items():
        pref = prefs.get(role.value, {})
        table.add_row(role.value, spec.category.value, pref.get("policy", "automatic"), _blank(pref.get("model")))
    console.print(table)


@agents_app.command("set-model")
def agents_set_model(
    role: str = typer.Argument(..., help="Agent role, e.g. developer."),
    model: Optional[str] = typer.Option(None, "--model", help="provider/model to pin."),
    policy: str = typer.Option("automatic", "--policy", help="automatic|pinned."),
    routing_mode: Optional[str] = typer.Option(None, "--routing-mode", help="Override routing mode for this agent."),
) -> None:
    """Configure which model an agent should use."""
    try:
        rt = _runtime()
        from nexus.tools.registry import ToolRuntime
        from nexus.agents.registry import AgentRegistry

        reg = AgentRegistry(rt.router, ToolRuntime(), db=rt.db)
        result = reg.set_preference(role, policy=policy, model=model, routing_mode=routing_mode)
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    console.print(f"[green]Updated[/green] {role}: {json.dumps(result, default=str)}")


# --------------------------------------------------------------------------- #
# memory
# --------------------------------------------------------------------------- #
@memory_app.command("remember")
def memory_remember(
    project_id: str = typer.Option(..., "--project"),
    category: str = typer.Option(..., "--category"),
    key: str = typer.Option(..., "--key"),
    value: str = typer.Option(..., "--value"),
    importance: float = typer.Option(0.5, "--importance"),
) -> None:
    """Store a project-scoped memory entry."""
    from nexus.memory.engine import MemoryEngine

    try:
        MemoryEngine(_runtime().db).remember(
            project_id, category=category, key=key, value=value, importance=importance
        )
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    console.print(f"[green]Remembered[/green] {category}/{key} for project '{project_id}'.")


@memory_app.command("list")
def memory_list(
    project_id: str = typer.Option(..., "--project"),
    category: Optional[str] = typer.Option(None, "--category"),
) -> None:
    """List memory entries for a project."""
    from nexus.memory.engine import MemoryEngine

    try:
        rows = MemoryEngine(_runtime().db).list(project_id, category=category)
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    table = Table(title=f"Memory: {project_id}", box=box.SIMPLE_HEAVY)
    table.add_column("category", style="cyan")
    table.add_column("key")
    table.add_column("value", overflow="fold")
    table.add_column("importance")
    for r in rows:
        table.add_row(r["category"], r["key"], r["value"], f"{r['importance']:.2f}")
    console.print(table if rows else "No memory entries.")


@memory_app.command("search")
def memory_search(
    project_id: str = typer.Option(..., "--project"),
    query: str = typer.Argument(...),
) -> None:
    """Keyword-search a project's memory."""
    from nexus.memory.engine import MemoryEngine

    try:
        rows = MemoryEngine(_runtime().db).search(project_id, query)
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    for r in rows:
        console.print(f"[cyan]{r['category']}/{r['key']}[/cyan]: {r['value']}")
    if not rows:
        console.print("No matches.")


@memory_app.command("forget")
def memory_forget(
    project_id: str = typer.Option(..., "--project"),
    key: str = typer.Option(..., "--key"),
    category: Optional[str] = typer.Option(None, "--category"),
) -> None:
    """Delete a memory entry."""
    from nexus.memory.engine import MemoryEngine

    try:
        n = MemoryEngine(_runtime().db).forget(project_id, key=key, category=category)
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    console.print(f"[green]Removed[/green] {n} entry(ies).")


# --------------------------------------------------------------------------- #
# usage
# --------------------------------------------------------------------------- #
@usage_app.command("show")
def usage_show(
    by: str = typer.Option("provider", "--by", help="provider|model|agent|project"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Show aggregated usage and estimated cost."""
    from nexus.intelligence.usage import UsageTracker

    try:
        tracker = UsageTracker(_runtime().db)
        rows = {
            "provider": tracker.by_provider,
            "model": tracker.by_model,
            "agent": tracker.by_agent,
            "project": tracker.by_project,
        }.get(by, tracker.by_provider)()
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    if json_out:
        console.print_json(json.dumps(rows, default=str))
        return
    table = Table(title=f"Usage by {by}", box=box.SIMPLE_HEAVY)
    table.add_column(by, style="cyan", overflow="fold")
    table.add_column("requests")
    table.add_column("input tok")
    table.add_column("output tok")
    table.add_column("est. cost (USD)")
    table.add_column("errors")
    for r in rows:
        table.add_row(
            _blank(r["name"]), str(r["requests"]), str(r["input_tokens"]),
            str(r["output_tokens"]), f"{r['estimated_cost'] or 0:.4f}", str(r["errors"]),
        )
    console.print(table if rows else "No usage recorded yet.")
    console.print("[dim]Costs are estimates derived from declared model pricing.[/dim]")


@usage_app.command("export")
def usage_export(
    output: Path = typer.Option(Path("nexus-usage.csv"), "--output", "-o"),
) -> None:
    """Export raw usage records to CSV."""
    from nexus.intelligence.usage import UsageTracker

    try:
        UsageTracker(_runtime().db).export_csv(str(output))
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    console.print(f"[green]Exported[/green] usage to {output}")


# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #
@config_app.command("path")
def config_path() -> None:
    """Print the state directory and config file location."""
    console.print(f"home:        {paths().home}")
    console.print(f"config file: {paths().config_file}")
    console.print(f"database:    {paths().db_path}")


@config_app.command("show")
def config_show() -> None:
    """Show effective settings."""
    s = get_settings()
    console.print_json(json.dumps({
        "execution_mode": s.execution_mode.value,
        "log_level": s.log_level,
        "default_routing_mode": s.default_routing_mode,
        "allow_cloud_providers": s.allow_cloud_providers,
        "local_only": s.local_only,
        "max_retries": s.max_retries,
        "request_timeout": s.request_timeout,
        "agent_concurrency": s.agent_concurrency,
        "telemetry_enabled": s.telemetry_enabled,
        "api_token_set": bool(s.api_token),
    }, indent=2))


@config_app.command("set")
def config_set(
    key: str = typer.Argument(..., help="Setting name, e.g. default_routing_mode."),
    value: str = typer.Argument(...),
) -> None:
    """Persist a setting to the config file (env vars still take precedence)."""
    try:
        data = _read_config_file()
        data[key] = _coerce(value)
        paths().ensure()
        paths().config_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        get_settings(reload=True)
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return
    console.print(f"[green]Set[/green] {key} = {data[key]!r} in {paths().config_file}")


@config_app.command("get")
def config_get(key: str = typer.Argument(...)) -> None:
    """Read a raw value from the config file."""
    console.print(json.dumps(_read_config_file().get(key), default=str))


def _read_config_file() -> dict:
    cf = paths().config_file
    if cf.exists():
        try:
            return json.loads(cf.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _coerce(value: str):
    low = value.strip().lower()
    if low in ("true", "false"):
        return low == "true"
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


# --------------------------------------------------------------------------- #
# run / serve
# --------------------------------------------------------------------------- #
@app.command()
def run(
    goal: str = typer.Argument(..., help="The engineering goal in natural language."),
    project: Path = typer.Option(Path("."), "--project", "-p", help="Project root the agents operate on."),
    mode: Optional[str] = typer.Option(None, "--mode", help="Routing mode: automatic|best_quality|fastest|lowest_cost|local_only|cloud_only|manual."),
    model: Optional[str] = typer.Option(None, "--model", help="Pin a provider/model (disables fallback)."),
    execution_mode: Optional[str] = typer.Option(None, "--execution-mode", help="trusted|restricted|sandboxed."),
    concurrency: Optional[int] = typer.Option(None, "--concurrency", help="Max parallel tasks."),
    verify: Optional[str] = typer.Option(None, "--verify", help="Command run to verify the outcome (e.g. 'pytest -q')."),
    project_id: Optional[str] = typer.Option(None, "--project-id", help="Scope memory/usage to a project id."),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Plan and execute a goal with the agent team, then verify the result."""
    from nexus.shared.types import ExecutionMode

    if mode and mode not in {m.value for m in RoutingMode}:
        err_console.print(f"[red]Unknown routing mode '{mode}'.[/red]")
        raise typer.Exit(code=2)
    try:
        exec_mode = ExecutionMode(execution_mode) if execution_mode else None
    except ValueError:
        err_console.print(f"[red]Unknown execution mode '{execution_mode}'.[/red]")
        raise typer.Exit(code=2)

    console.print(Panel.fit(f"[bold]Goal:[/bold] {goal}\n[bold]Project:[/bold] {project.resolve()}"))
    try:
        report = _run(_runtime().orchestrator.run_goal(
            goal,
            project_root=project,
            routing_mode=mode,
            preferred_model=model,
            execution_mode=exec_mode,
            concurrency=concurrency,
            verify_command=verify,
            project_id=project_id,
        ))
    except Exception as exc:  # noqa: BLE001
        _handle(exc)
        return

    if json_out:
        console.print_json(json.dumps(report.to_dict(), default=str))
        return

    table = Table(title="Tasks", box=box.SIMPLE_HEAVY)
    table.add_column("id", style="cyan", no_wrap=True)
    table.add_column("agent")
    table.add_column("status")
    table.add_column("model", overflow="fold")
    table.add_column("tools")
    for o in report.schedule.outcomes:
        colour = "green" if o.status.value == "succeeded" else "red"
        table.add_row(
            o.task.id, o.task.agent_role.value,
            f"[{colour}]{o.status.value}[/{colour}]",
            _blank(getattr(o.result, "model", None)),
            str(getattr(o.result, "tool_calls_made", 0)),
        )
    console.print(table)
    console.print(report.summary_text())
    if report.models_used:
        console.print(f"models used: {', '.join(report.models_used)}")
    console.print(f"duration: {report.duration_ms:.0f} ms")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8765, "--port"),
    reload: bool = typer.Option(False, "--reload"),
) -> None:
    """Start the REST API server (FastAPI + uvicorn)."""
    try:
        import uvicorn
    except ImportError:
        err_console.print("[red]uvicorn is not installed.[/red] Install it with `pip install 'uvicorn[standard]'`.")
        raise typer.Exit(code=1)
    from nexus.apps.api.main import create_app

    token_note = "set" if get_settings().api_token else "NOT set (API open on localhost only)"
    console.print(f"API token: {token_note}")
    console.print(f"Docs: http://{host}:{port}/docs")
    uvicorn.run(create_app(), host=host, port=port, reload=reload)


def main() -> None:
    """Console-script fallback (``python -m nexus.apps.cli.main``)."""
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
