from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import polars as pl
from pydantic import BaseModel, Field

_EVENT_SCHEMA = {
    "event_id": pl.Utf8,
    "event_type": pl.Utf8,
    "entity_type": pl.Utf8,
    "entity_id": pl.Utf8,
    "occurred_at": pl.Datetime("us"),
    "recorded_at": pl.Datetime("us"),
    "source_system": pl.Utf8,
    "payload": pl.Utf8,
}


class Event(BaseModel):
    """A single business event with distinct occurrence and recording timestamps."""

    event_id: str
    event_type: str
    entity_type: str
    entity_id: str
    occurred_at: datetime
    recorded_at: datetime
    source_system: str
    payload: dict[str, Any] = Field(default_factory=dict)


class EventLog:
    """Append-only history of business events (the canonical simulation record).

    Events carry both ``occurred_at`` (when the thing happened in the simulated
    world) and ``recorded_at`` (when the source system wrote it down), which is
    what makes late-arriving / out-of-order data representable later.
    """

    def __init__(self) -> None:
        self._events: list[Event] = []

    def append(self, event: Event) -> None:
        self._events.append(event)

    def __len__(self) -> int:
        return len(self._events)

    def __iter__(self) -> Iterator[Event]:
        return iter(self._events)

    def to_frame(self) -> pl.DataFrame:
        """Event log as a Polars frame (payload JSON-encoded)."""
        rows = [
            {
                "event_id": e.event_id,
                "event_type": e.event_type,
                "entity_type": e.entity_type,
                "entity_id": e.entity_id,
                "occurred_at": e.occurred_at,
                "recorded_at": e.recorded_at,
                "source_system": e.source_system,
                "payload": json.dumps(e.payload),
            }
            for e in self._events
        ]
        if not rows:
            return pl.DataFrame(schema=_EVENT_SCHEMA)
        return pl.DataFrame(rows, schema=_EVENT_SCHEMA)

    def to_records(self) -> list[dict[str, Any]]:
        return [e.model_dump() for e in self._events]
