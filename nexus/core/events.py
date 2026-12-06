"""In-process event system used for live progress streaming.

Agents, tools and the engine publish structured events. The API relays them over
Server-Sent Events; the CLI renders them; the desktop app subscribes. Events are
also persisted (see ``nexus.core.db``) for execution history.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Callable

from nexus.security.redaction import redact_text


@dataclass
class Event:
    type: str
    data: dict[str, Any] = field(default_factory=dict)
    session_id: str | None = None
    task_id: str | None = None
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "data": self.data,
            "session_id": self.session_id,
            "task_id": self.task_id,
            "timestamp": self.timestamp.isoformat(),
        }

    def redacted(self) -> "Event":
        return Event(
            type=self.type,
            data=_redact(self.data),
            session_id=self.session_id,
            task_id=self.task_id,
            timestamp=self.timestamp,
        )


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


class EventBus:
    """A minimal async pub/sub bus with bounded per-subscriber queues."""

    def __init__(self, max_queue: int = 1000) -> None:
        self._subscribers: list[asyncio.Queue[Event]] = []
        self._sync_handlers: list[Callable[[Event], None]] = []
        self._max_queue = max_queue
        self._history: list[Event] = []

    def subscribe(self) -> "asyncio.Queue[Event]":
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=self._max_queue)
        self._subscribers.append(queue)
        return queue

    def unsubscribe(self, queue: "asyncio.Queue[Event]") -> None:
        if queue in self._subscribers:
            self._subscribers.remove(queue)

    def on_event(self, handler: Callable[[Event], None]) -> None:
        """Register a synchronous listener (used to persist events)."""
        self._sync_handlers.append(handler)

    def publish(self, event: Event) -> None:
        event = event.redacted()
        self._history.append(event)
        if len(self._history) > 2000:
            self._history = self._history[-1000:]
        for handler in list(self._sync_handlers):
            try:
                handler(event)
            except Exception:  # noqa: BLE001
                pass
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # Drop oldest to keep the stream live rather than block producers.
                try:
                    queue.get_nowait()
                    queue.put_nowait(event)
                except Exception:  # noqa: BLE001
                    pass

    async def stream(self, session_id: str | None = None) -> AsyncIterator[Event]:
        queue = self.subscribe()
        try:
            while True:
                event = await queue.get()
                if session_id is None or event.session_id in (None, session_id):
                    yield event
        finally:
            self.unsubscribe(queue)

    @property
    def history(self) -> list[Event]:
        return list(self._history)
