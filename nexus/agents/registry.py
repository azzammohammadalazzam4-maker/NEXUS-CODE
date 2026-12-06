"""Agent registry and per-agent model preferences.

Different agents can use different models. Preferences are user-defined and
persisted in ``user_preferences``; they are not hardcoded assignments.
"""

from __future__ import annotations

from nexus.agents.base import AgentSpec, BaseAgent
from nexus.agents.specialized import AGENT_SPECS
from nexus.core.db import Database, json_dumps, json_loads
from nexus.intelligence.router import AdaptiveModelRouter
from nexus.shared.errors import NotFoundError
from nexus.shared.types import AgentModelPolicy, AgentRole, RoutingMode
from nexus.tools.registry import ToolRuntime

_PREF_KEY = "agent_models"


class AgentRegistry:
    def __init__(
        self,
        router: AdaptiveModelRouter,
        tools: ToolRuntime,
        *,
        db: Database | None = None,
        events=None,
        project_id: str | None = None,
    ) -> None:
        self.router = router
        self.tools = tools
        self.db = db
        self.events = events
        self.project_id = project_id

    # -- agents ----------------------------------------------------------- #
    def get(self, role: AgentRole | str) -> BaseAgent:
        resolved = _resolve_role(role)
        spec = self._with_preferences(AGENT_SPECS[resolved])
        return BaseAgent(
            spec, self.router, self.tools, db=self.db, events=self.events, project_id=self.project_id
        )

    def all(self) -> list[BaseAgent]:
        return [self.get(role) for role in AGENT_SPECS]

    def spec(self, role: AgentRole | str) -> AgentSpec:
        return AGENT_SPECS[_resolve_role(role)]

    # -- preferences ------------------------------------------------------ #
    def set_preference(
        self,
        role: AgentRole | str,
        *,
        policy: str = "automatic",
        model: str | None = None,
        routing_mode: str | None = None,
    ) -> dict:
        resolved = _resolve_role(role)
        try:
            AgentModelPolicy(policy)
        except ValueError as exc:
            raise NotFoundError(f"Unknown model policy '{policy}'.") from exc
        if routing_mode:
            RoutingMode(routing_mode)  # validate
        prefs = self._read_prefs()
        prefs[resolved.value] = {"policy": policy, "model": model, "routing_mode": routing_mode}
        self._write_prefs(prefs)
        return prefs[resolved.value]

    def get_preferences(self) -> dict:
        return self._read_prefs()

    def _with_preferences(self, spec: AgentSpec) -> AgentSpec:
        prefs = self._read_prefs().get(spec.role.value)
        if not prefs:
            return spec
        spec = AgentSpec(**{**spec.__dict__})  # shallow copy
        try:
            spec.model_policy = AgentModelPolicy(prefs.get("policy", "automatic"))
        except ValueError:
            spec.model_policy = AgentModelPolicy.AUTOMATIC
        spec.preferred_model = prefs.get("model") or spec.preferred_model
        if prefs.get("routing_mode"):
            spec.routing_mode = RoutingMode(prefs["routing_mode"])
        return spec

    def _read_prefs(self) -> dict:
        if not self.db:
            return {}
        row = self.db.query_one("SELECT value_json FROM user_preferences WHERE key = ?", (_PREF_KEY,))
        return json_loads(row["value_json"], {}) if row else {}

    def _write_prefs(self, prefs: dict) -> None:
        if not self.db:
            return
        from datetime import datetime, timezone

        self.db.execute(
            "INSERT OR REPLACE INTO user_preferences (key, value_json, updated_at) VALUES (?,?,?)",
            (_PREF_KEY, json_dumps(prefs), datetime.now(timezone.utc).isoformat()),
        )


def _resolve_role(role: AgentRole | str) -> AgentRole:
    if isinstance(role, AgentRole):
        return role
    try:
        return AgentRole(role)
    except ValueError as exc:
        raise NotFoundError(f"Unknown agent role '{role}'.") from exc
