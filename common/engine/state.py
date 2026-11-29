"""Persisted simulation state (ADR-004).

``SimState`` holds only what future processing needs: open/in-flight
entities, resource pools and queues, published-but-unconsumed slots, rolling
per-entity summaries, the defect deferral queue and ID counters. Closed
history lives in the ground-truth batches, never here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import polars as pl

from common.schemas.dataset import DatasetSpec
from common.simulation.kernel import EventCalendar


@dataclass
class SimState:
    """The engine's persisted state: tables, calendar, counters and metadata."""

    tables: dict[str, pl.DataFrame] = field(default_factory=dict)
    calendar: EventCalendar = field(default_factory=EventCalendar)
    counters: dict[str, int] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)

    # -- tables ------------------------------------------------------------

    def table(self, name: str, schema: dict[str, Any] | None = None) -> pl.DataFrame:
        """A state table, creating it (typed, empty) on first access."""
        if name not in self.tables:
            self.tables[name] = pl.DataFrame(schema=schema or {})
        return self.tables[name]

    def ensure_table(self, name: str, spec: DatasetSpec) -> pl.DataFrame:
        """A state table typed from a catalog entity's business schema."""
        if name not in self.tables:
            self.tables[name] = pl.DataFrame(schema=spec.polars_schema())
        return self.tables[name]

    def set_table(self, name: str, frame: pl.DataFrame) -> None:
        self.tables[name] = frame

    # -- counters ----------------------------------------------------------

    def bump(self, counter: str) -> int:
        """Increment and return the counter's new value (first bump -> 1)."""
        self.counters[counter] = self.counters.get(counter, 0) + 1
        return self.counters[counter]

    def counter(self, counter: str) -> int:
        return self.counters.get(counter, 0)
