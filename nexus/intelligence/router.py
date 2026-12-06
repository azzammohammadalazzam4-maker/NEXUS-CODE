"""Adaptive Model Router.

Selects a model for a structured task by filtering on required capabilities and
policy, then scoring candidates according to the requested routing mode. Every
decision carries a human-readable explanation, and the router never selects a
model that does not declare the required capabilities.

It also owns provider fallback: bounded retries with exponential backoff for
retryable errors, and a controlled switch to a compatible alternative model/agent
when allowed.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Awaitable, Callable

from nexus.core.config import Settings
from nexus.core.db import Database
from nexus.core.events import EventBus
from nexus.core.logging_setup import get_logger
from nexus.intelligence.adaptive import AdaptiveIntelligence
from nexus.intelligence.usage import UsageTracker
from nexus.providers.registry import ModelRegistry
from nexus.providers.store import ProviderStore
from nexus.security.policy import enforce_local_only, source_sharing_allowed
from nexus.shared.errors import (
    NexusError,
    ProviderError,
    UnsupportedCapabilityError,
)
from nexus.shared.schemas import (
    GenerationRequest,
    GenerationResult,
    ModelInfo,
    RoutingDecision,
    TaskProfile,
    UsageRecord,
)
from nexus.shared.types import Capability, RoutingMode, TaskCategory

log = get_logger("router")


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


class NoCompatibleModelError(UnsupportedCapabilityError):
    code = "no_compatible_model"


class AdaptiveModelRouter:
    def __init__(
        self,
        registry: ModelRegistry,
        store: ProviderStore,
        settings: Settings,
        *,
        events: EventBus | None = None,
        db: Database | None = None,
    ) -> None:
        self.registry = registry
        self.store = store
        self.settings = settings
        self.events = events
        self.adaptive = AdaptiveIntelligence(db) if db else None
        self.usage = UsageTracker(db) if db else None

    # ------------------------------------------------------------------ #
    # Selection
    # ------------------------------------------------------------------ #
    def select(
        self,
        profile: TaskProfile,
        *,
        mode: RoutingMode | None = None,
        preferred: str | None = None,
    ) -> RoutingDecision:
        resolved_mode = mode or RoutingMode(self.settings.default_routing_mode)
        local_only = self.settings.local_only or resolved_mode == RoutingMode.LOCAL_ONLY

        candidates = self._candidates(profile, resolved_mode, local_only=local_only)
        if not candidates:
            raise NoCompatibleModelError(
                self._explain_no_candidates(profile, resolved_mode)
            )

        if resolved_mode == RoutingMode.MANUAL:
            if not preferred:
                raise NoCompatibleModelError(
                    "Manual routing mode requires an explicit model selection."
                )
            model = self._find(candidates, preferred)
            if model is None:
                raise NoCompatibleModelError(
                    f"Manually selected model '{preferred}' is unavailable or lacks the "
                    f"required capabilities {sorted(c.value for c in profile.required_capabilities)}."
                )
            return self._decide(resolved_mode, model, "Manual selection by the user.", candidates)

        ranked = self._rank(candidates, profile, resolved_mode)
        best, reason = ranked[0]
        # Honour an explicit preference within automatic mode when compatible.
        if preferred and resolved_mode == RoutingMode.AUTOMATIC:
            preferred_model = self._find(candidates, preferred)
            if preferred_model is not None:
                best, reason = preferred_model, f"User-preferred model '{preferred}' (compatible)."
        return self._decide(resolved_mode, best, reason, candidates)

    def _candidates(
        self, profile: TaskProfile, mode: RoutingMode, *, local_only: bool
    ) -> list[ModelInfo]:
        enabled_providers = {p.id: p for p in self.store.list(enabled_only=True)}
        out: list[ModelInfo] = []
        for model in self.registry.list():
            provider = enabled_providers.get(model.provider_id)
            if provider is None or not model.available:
                continue
            if local_only and not model.is_local:
                continue
            if mode == RoutingMode.CLOUD_ONLY and model.is_local:
                continue
            if not self.settings.allow_cloud_providers and not model.is_local:
                continue
            if not profile.required_capabilities.issubset(model.capabilities):
                continue
            if (
                profile.estimated_context_tokens
                and model.context_window
                and model.context_window < profile.estimated_context_tokens
            ):
                continue
            out.append(model)
        return out

    def _rank(
        self, candidates: list[ModelInfo], profile: TaskProfile, mode: RoutingMode
    ) -> list[tuple[ModelInfo, str]]:
        category = profile.category
        costs = {m.provider_id + "/" + m.model_id: self._cost(m) for m in candidates}
        lats = {m.provider_id + "/" + m.model_id: self._avg_latency(m, category) for m in candidates}
        known_costs = [c for c in costs.values() if c is not None]
        known_lats = [l for l in lats.values() if l is not None]
        max_cost = max(known_costs) if known_costs else 0.0
        max_lat = max(known_lats) if known_lats else 0.0

        scored: list[tuple[ModelInfo, str, float]] = []
        for model in candidates:
            key = model.provider_id + "/" + model.model_id
            quality = self._quality(model)
            adapt = self.adaptive.model_score(category, model.provider_id, model.model_id) if self.adaptive else None
            cost = costs[key]
            latency = lats[key]

            if mode == RoutingMode.BEST_QUALITY:
                score = quality + (adapt or 0.0) * 0.5
                reason = f"highest quality score ({quality:.2f}); history weight {(adapt or 0):.2f}"
            elif mode == RoutingMode.FASTEST:
                score = -(latency if latency is not None else (max_lat + 1 if max_lat else 1e9))
                reason = (
                    f"lowest measured latency ({latency:.0f} ms)"
                    if latency is not None
                    else "no latency history; preferred local/smaller model"
                )
            elif mode == RoutingMode.LOWEST_COST:
                score = -(cost if cost is not None else (max_cost + 1 if max_cost else 1e9))
                reason = (
                    f"lowest known cost ({cost:.4f}/1k combined)"
                    if cost is not None
                    else "cost unknown for all candidates; preferred free/local model"
                )
            else:  # AUTOMATIC / LOCAL_ONLY / CLOUD_ONLY / MANUAL fallback
                cost_pen = (cost / max_cost) if (cost is not None and max_cost) else (0.0 if model.is_local else 0.3)
                lat_pen = (latency / max_lat) if (latency is not None and max_lat) else 0.0
                score = 0.45 * quality + 0.35 * (adapt if adapt is not None else 0.5) - 0.15 * cost_pen - 0.10 * lat_pen
                if model.user_preferred:
                    score += 0.10
                parts = [f"quality {quality:.2f}"]
                parts.append(f"history {(adapt if adapt is not None else 0.5):.2f}")
                if cost is not None:
                    parts.append(f"cost {cost:.4f}")
                if latency is not None:
                    parts.append(f"latency {latency:.0f}ms")
                if model.user_preferred:
                    parts.append("user-preferred")
                reason = "balanced score from " + ", ".join(parts)
            scored.append((model, reason, score))

        scored.sort(key=lambda t: t[2], reverse=True)
        return [(m, r) for m, r, _ in scored]

    def _quality(self, model: ModelInfo) -> float:
        score = 0.0
        if model.context_window:
            score += min(model.context_window / 200_000.0, 1.0)
        caps = model.capabilities
        if Capability.TOOL_CALLING in caps:
            score += 0.2
        if Capability.STRUCTURED_JSON in caps:
            score += 0.1
        if Capability.IMAGE_INPUT in caps:
            score += 0.05
        if model.user_preferred:
            score += 0.2
        return round(score, 4)

    def _cost(self, model: ModelInfo) -> float | None:
        if model.is_local:
            return 0.0
        if model.input_price_per_1k is None and model.output_price_per_1k is None:
            return None
        return (model.input_price_per_1k or 0.0) + (model.output_price_per_1k or 0.0)

    def _avg_latency(self, model: ModelInfo, category: TaskCategory) -> float | None:
        if not self.adaptive:
            return None
        return self.adaptive.avg_duration_ms(category, model.provider_id, model.model_id)

    def _find(self, candidates: list[ModelInfo], ref: str) -> ModelInfo | None:
        for model in candidates:
            if f"{model.provider_id}/{model.model_id}" == ref or model.model_id == ref:
                return model
        return None

    def _decide(
        self,
        mode: RoutingMode,
        model: ModelInfo,
        reason: str,
        candidates: list[ModelInfo],
    ) -> RoutingDecision:
        decision = RoutingDecision(
            mode=mode,
            model=model,
            reason=reason,
            candidates_considered=len(candidates),
            estimated_cost=self._cost(model),
        )
        if self.events:
            self.events.publish(
                _event(
                    "router.decision",
                    {
                        "mode": mode.value,
                        "model": f"{model.provider_id}/{model.model_id}",
                        "reason": reason,
                        "candidates": len(candidates),
                    },
                )
            )
        if self.usage is not None:
            self.store.db.execute(
                "INSERT INTO routing_events (mode, provider_id, model_id, reason, fallback_used, task_category, created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (mode.value, model.provider_id, model.model_id, reason[:300], 0, "general", _utc()),
            )
        return decision

    def _explain_no_candidates(self, profile: TaskProfile, mode: RoutingMode) -> str:
        available = self.registry.list()
        if not available:
            return (
                "No models are registered. Add a provider and refresh its models first "
                "(e.g. `nexus providers add ...`)."
            )
        missing = sorted(c.value for c in profile.required_capabilities)
        return (
            f"No model satisfies required capabilities {missing} in mode '{mode.value}'. "
            f"{len(available)} model(s) are registered; check capabilities, availability, "
            "local-only/cloud-only constraints and provider enablement."
        )

    # ------------------------------------------------------------------ #
    # Execution with fallback
    # ------------------------------------------------------------------ #
    async def generate(
        self,
        profile: TaskProfile,
        build_request: Callable[[ModelInfo], GenerationRequest],
        *,
        mode: RoutingMode | None = None,
        preferred: str | None = None,
        agent_role: str | None = None,
        project_id: str | None = None,
        strict_manual: bool = False,
    ) -> GenerationResult:
        """Route, then execute with bounded retries and controlled fallback.

        ``build_request`` receives the selected :class:`ModelInfo` so the caller
        can adapt the request (e.g. only attach tools when the model declares the
        tool-calling capability).

        ``strict_manual`` disables fallback entirely: if the user pinned a model,
        NEXUS never silently switches to another one.
        """
        resolved_mode = mode or RoutingMode(self.settings.default_routing_mode)
        local_only = self.settings.local_only or resolved_mode == RoutingMode.LOCAL_ONLY
        decision = self.select(profile, mode=resolved_mode, preferred=preferred)

        attempts: list[ModelInfo] = [decision.model]
        if not strict_manual:
            attempts.extend(self._fallback_order(decision.model, profile, local_only))

        last_error: Exception | None = None
        for index, model in enumerate(attempts):
            enforce_local_only(model.is_local, local_only=local_only)
            if not source_sharing_allowed(
                local_only=local_only, is_local=model.is_local, allow_cloud=self.settings.allow_cloud_providers
            ):
                continue
            try:
                result = await self._execute(model, build_request(model), project_id=project_id)
                if index > 0 and self.events:
                    self.events.publish(
                        _event(
                            "provider.fallback",
                            {"from": f"{decision.model.provider_id}/{decision.model.model_id}",
                             "to": f"{model.provider_id}/{model.model_id}", "reason": str(last_error)},
                        )
                    )
                if self.adaptive:
                    self.adaptive.record(
                        category=profile.category,
                        provider_id=model.provider_id,
                        model_id=model.model_id,
                        agent_role=agent_role,
                        success=True,
                        duration_ms=result.latency_ms,
                    )
                return result
            except ProviderError as exc:
                last_error = exc
                log.warning("Provider %s/%s failed: %s", model.provider_id, model.model_id, exc.message)
                if self.adaptive:
                    self.adaptive.record(
                        category=profile.category,
                        provider_id=model.provider_id,
                        model_id=model.model_id,
                        agent_role=agent_role,
                        success=False,
                        duration_ms=None,
                    )
                if not exc.retryable or strict_manual:
                    if strict_manual:
                        raise
                    continue
        if last_error is not None:
            raise last_error
        raise NoCompatibleModelError("No compatible model could execute the request.")

    async def _execute(
        self, model: ModelInfo, request: GenerationRequest, *, project_id: str | None
    ) -> GenerationResult:
        adapter = self.store.get_adapter(model.provider_id)
        request.model = model.model_id
        last_exc: ProviderError | None = None
        for attempt in range(self.settings.max_retries):
            try:
                result = await adapter.generate(request)
                self._record_usage(model, result, project_id)
                return result
            except ProviderError as exc:
                last_exc = exc
                if not exc.retryable:
                    raise
                if attempt < self.settings.max_retries - 1:
                    await asyncio.sleep(min(2 ** attempt * 0.5, 8.0))
        assert last_exc is not None
        raise last_exc

    def _record_usage(self, model: ModelInfo, result: GenerationResult, project_id: str | None) -> None:
        if not self.usage:
            return
        cost = self.usage.estimate_cost(
            result.usage,
            input_price_per_1k=model.input_price_per_1k,
            output_price_per_1k=model.output_price_per_1k,
        )
        self.usage.record(
            UsageRecord(
                provider_id=model.provider_id,
                model_id=model.model_id,
                project_id=project_id,
                input_tokens=result.usage.input_tokens,
                output_tokens=result.usage.output_tokens,
                cached_tokens=result.usage.cached_tokens,
                duration_ms=result.latency_ms,
                estimated_cost=cost,
            )
        )

    def _fallback_order(
        self, chosen: ModelInfo, profile: TaskProfile, local_only: bool
    ) -> list[ModelInfo]:
        others = [
            m
            for m in self._candidates(profile, RoutingMode.AUTOMATIC, local_only=local_only)
            if (m.provider_id, m.model_id) != (chosen.provider_id, chosen.model_id)
        ]
        # Prefer providers the user configured as fallbacks for the chosen provider.
        provider = self.store.get(chosen.provider_id)
        priority = set(provider.fallback_provider_ids) if provider else set()
        others.sort(key=lambda m: (m.provider_id not in priority, not m.user_preferred))
        return others


def _event(event_type: str, data: dict):
    from nexus.core.events import Event

    return Event(type=event_type, data=data)
