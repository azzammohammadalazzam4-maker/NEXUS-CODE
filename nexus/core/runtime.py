"""Runtime container wiring the engine components together.

The :class:`Runtime` is the single entry point used by the CLI, the API and the
SDK. It owns the database, the event bus and the lazily-constructed subsystem
instances (provider store, model registry, router, orchestrator).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from nexus.core.config import Settings, get_settings, set_home
from nexus.core.db import Database
from nexus.core.events import Event, EventBus
from nexus.core.logging_setup import get_logger

if TYPE_CHECKING:  # pragma: no cover - typing only
    from nexus.agents.orchestrator import Orchestrator
    from nexus.intelligence.router import AdaptiveModelRouter
    from nexus.providers.registry import ModelRegistry
    from nexus.providers.store import ProviderStore

log = get_logger("runtime")


class Runtime:
    def __init__(
        self,
        settings: Settings | None = None,
        db: Database | None = None,
        events: EventBus | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.events = events or EventBus()
        self.db = db or Database()
        self.db.migrate()
        self._provider_store: "ProviderStore | None" = None
        self._registry: "ModelRegistry | None" = None
        self._router: "AdaptiveModelRouter | None" = None
        self._orchestrator: "Orchestrator | None" = None

    # -- subsystem accessors (lazy, avoids circular imports) -------------- #
    @property
    def provider_store(self) -> "ProviderStore":
        if self._provider_store is None:
            from nexus.providers.store import ProviderStore

            self._provider_store = ProviderStore(self.db)
        return self._provider_store

    @property
    def registry(self) -> "ModelRegistry":
        if self._registry is None:
            from nexus.providers.registry import ModelRegistry

            self._registry = ModelRegistry(self.db)
        return self._registry

    @property
    def router(self) -> "AdaptiveModelRouter":
        if self._router is None:
            from nexus.intelligence.router import AdaptiveModelRouter

            self._router = AdaptiveModelRouter(
                self.registry, self.provider_store, self.settings, events=self.events, db=self.db
            )
        return self._router

    @property
    def orchestrator(self) -> "Orchestrator":
        if self._orchestrator is None:
            from nexus.agents.orchestrator import Orchestrator

            self._orchestrator = Orchestrator(self)
        return self._orchestrator

    # -- lifecycle -------------------------------------------------------- #
    def publish(self, event_type: str, data: dict | None = None, **kwargs) -> None:
        self.events.publish(Event(type=event_type, data=data or {}, **kwargs))

    async def aclose(self) -> None:
        if self._provider_store is not None:
            await self._provider_store.aclose()
        self.db.close()


_runtime: Runtime | None = None


def get_runtime(*, home: str | None = None, reload: bool = False) -> Runtime:
    """Return the process-wide runtime singleton."""
    global _runtime
    if home is not None:
        set_home(home)
    if _runtime is None or reload:
        _runtime = Runtime(get_settings(reload=reload))
    return _runtime


def set_runtime(runtime: Runtime | None) -> None:
    global _runtime
    _runtime = runtime
