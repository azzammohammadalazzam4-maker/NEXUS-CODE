"""Adaptive router tests: capability filtering, modes, fallback and usage."""

from __future__ import annotations

import pytest

from nexus.intelligence.router import NoCompatibleModelError
from nexus.shared.errors import ProviderNetworkError
from nexus.shared.schemas import ModelInfo, TaskProfile
from nexus.shared.types import Capability, ProviderType, RoutingMode, TaskCategory


def _profile(*caps: Capability, tokens: int | None = None) -> TaskProfile:
    return TaskProfile(
        category=TaskCategory.CODE_GENERATION,
        required_capabilities=set(caps) or {Capability.TEXT_GENERATION},
        estimated_context_tokens=tokens,
    )


def _model(provider_id: str, model_id: str, *, caps, is_local=False, context_window=100_000) -> ModelInfo:
    return ModelInfo(
        provider_id=provider_id,
        model_id=model_id,
        provider_type=ProviderType.CUSTOM_OPENAI,
        capabilities=set(caps),
        is_local=is_local,
        context_window=context_window,
    )


def test_select_returns_a_capable_model(runtime, register_provider):
    register_provider("p", models=[
        _model("p", "no-tools", caps={Capability.TEXT_GENERATION}),
        _model("p", "with-tools", caps={Capability.TEXT_GENERATION, Capability.TOOL_CALLING}),
    ])
    decision = runtime.router.select(_profile(Capability.TOOL_CALLING))
    assert decision.model.model_id == "with-tools"
    assert Capability.TOOL_CALLING in decision.model.capabilities


def test_select_raises_when_no_model_matches_capability(runtime, register_provider):
    register_provider("p", models=[_model("p", "m", caps={Capability.TEXT_GENERATION})])
    with pytest.raises(NoCompatibleModelError):
        runtime.router.select(_profile(Capability.IMAGE_INPUT))


def test_select_raises_when_no_models_registered(runtime):
    with pytest.raises(NoCompatibleModelError):
        runtime.router.select(_profile())


def test_manual_mode_requires_a_preference(runtime, register_provider):
    register_provider("p")
    with pytest.raises(NoCompatibleModelError):
        runtime.router.select(_profile(), mode=RoutingMode.MANUAL)


def test_manual_mode_returns_the_preferred_model(runtime, register_provider):
    register_provider("p", models=[_model("p", "a", caps={Capability.TEXT_GENERATION}),
                                   _model("p", "b", caps={Capability.TEXT_GENERATION})])
    decision = runtime.router.select(_profile(), mode=RoutingMode.MANUAL, preferred="p/b")
    assert decision.model.model_id == "b"


def test_local_only_mode_excludes_cloud_models(runtime, register_provider):
    register_provider("cloud", is_local=False, models=[_model("cloud", "big", caps={Capability.TEXT_GENERATION})])
    with pytest.raises(NoCompatibleModelError):
        runtime.router.select(_profile(), mode=RoutingMode.LOCAL_ONLY)


def test_local_only_mode_selects_local_model(runtime, register_provider):
    register_provider("cloud", is_local=False, models=[_model("cloud", "big", caps={Capability.TEXT_GENERATION})])
    register_provider("local", is_local=True, models=[
        _model("local", "llama", caps={Capability.TEXT_GENERATION}, is_local=True)
    ])
    decision = runtime.router.select(_profile(), mode=RoutingMode.LOCAL_ONLY)
    assert decision.model.is_local is True
    assert decision.model.provider_id == "local"


def test_cloud_only_mode_excludes_local_models(runtime, register_provider):
    register_provider("local", is_local=True, models=[
        _model("local", "llama", caps={Capability.TEXT_GENERATION}, is_local=True)
    ])
    with pytest.raises(NoCompatibleModelError):
        runtime.router.select(_profile(), mode=RoutingMode.CLOUD_ONLY)


async def test_generate_records_usage(runtime, register_provider):
    from nexus.shared.schemas import GenerationRequest

    register_provider("p", models=[_model("p", "m", caps={Capability.TEXT_GENERATION})])
    result = await runtime.router.generate(
        _profile(), lambda model: GenerationRequest(model=model.model_id)
    )
    assert result.provider_id == "p"
    rows = runtime.db.query("SELECT * FROM usage_records")
    assert len(rows) == 1
    assert rows[0]["provider_id"] == "p"
    assert rows[0]["input_tokens"] == 10


async def test_generate_falls_back_to_another_provider(runtime, register_provider):
    from nexus.shared.schemas import GenerationRequest

    runtime.settings.max_retries = 1  # keep the test fast: no backoff sleeps
    # The higher-quality provider always fails; the router must fall back.
    register_provider(
        "primary", fail_times=99,
        models=[_model("primary", "p1", caps={Capability.TEXT_GENERATION}, context_window=200_000)],
    )
    register_provider(
        "backup",
        models=[_model("backup", "b1", caps={Capability.TEXT_GENERATION}, context_window=4_000)],
    )
    result = await runtime.router.generate(
        _profile(), lambda model: GenerationRequest(model=model.model_id)
    )
    assert result.provider_id == "backup"


async def test_strict_manual_does_not_fall_back(runtime, register_provider):
    from nexus.shared.schemas import GenerationRequest

    runtime.settings.max_retries = 1
    register_provider(
        "primary", fail_times=99,
        models=[_model("primary", "p1", caps={Capability.TEXT_GENERATION}, context_window=200_000)],
    )
    register_provider(
        "backup",
        models=[_model("backup", "b1", caps={Capability.TEXT_GENERATION}, context_window=4_000)],
    )
    with pytest.raises(ProviderNetworkError):
        await runtime.router.generate(
            _profile(),
            lambda model: GenerationRequest(model=model.model_id),
            mode=RoutingMode.MANUAL,
            preferred="primary/p1",
            strict_manual=True,
        )

