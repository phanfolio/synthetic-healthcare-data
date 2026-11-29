"""Serializable event-calendar kernel (ADR-002).

Replaces SimPy: the calendar is a plain heap of :class:`ScheduledEvent`
records totally ordered by ``(at_us, priority, seq)``, with cancel tombstones
and a frame round-trip for persistence. Same-timestamp ordering is part of the
engine contract (priority classes below), so day boundaries and processes
cannot change the outcome of a run.
"""

from __future__ import annotations

import heapq
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import polars as pl

#: Priority classes (ADR-002): lower pops first at the same instant.
PRIORITY_RELEASE = 10  # discharge, bed-clean-complete, slot release, shift end
PRIORITY_COMPLETION = 20  # appointment outcome, claim adjudication
PRIORITY_ASSIGNMENT = 30  # bed assignment, booking, float assignment
PRIORITY_ARRIVAL = 40  # arrivals and new requests
PRIORITY_PUBLICATION = 50  # slot publishing, shift schedule publishing
PRIORITY_SNAPSHOT = 90  # snapshots and observation

_FRAME_SCHEMA: dict[str, Any] = {
    "at_us": pl.Int64,
    "priority": pl.Int32,
    "seq": pl.Int64,
    "kind": pl.Utf8,
    "key": pl.Utf8,
    "payload": pl.Utf8,
}


def canonical_payload(payload: str | dict[str, Any] | None) -> str:
    """Canonical JSON for the event payload (sort_keys, no nested datetimes)."""
    if payload is None or payload == "":
        return "{}"
    if isinstance(payload, str):
        return payload
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def _default(value: Any) -> str:
    return str(value)


@dataclass(frozen=True, order=True)
class ScheduledEvent:
    """A calendar entry; total order is (at_us, priority, seq)."""

    at_us: int  # UTC epoch microseconds
    priority: int  # tie-break class, lower first
    seq: int  # monotonic, persisted counter -> total order
    kind: str  # handler key, e.g. "hs.discharge_due"
    key: str  # entity key, e.g. encounter_id
    payload: str = field(default="{}")  # canonical JSON

    @property
    def at(self) -> datetime:
        """The scheduled instant as a timezone-aware UTC datetime."""
        return datetime.fromtimestamp(self.at_us / 1_000_000, tz=UTC)

    def payload_dict(self) -> dict[str, Any]:
        return json.loads(self.payload) if self.payload else {}


class EventCalendar:
    """A heap of scheduled events with persisted cancel tombstones.

    ``schedule`` returns the event's ``seq`` so handlers can cancel it later.
    Cancellation is a tombstone (persisted with the calendar) rather than a
    heap surgery, which keeps ``to_frame``/``from_frame`` trivially faithful.
    """

    __slots__ = ("_cancelled", "_heap", "_next_seq")

    def __init__(
        self,
        heap: list[ScheduledEvent] | None = None,
        cancelled: set[int] | None = None,
        next_seq: int = 1,
    ) -> None:
        self._heap: list[ScheduledEvent] = list(heap or [])
        heapq.heapify(self._heap)
        self._cancelled: set[int] = set(cancelled or ())
        # seq must never be reused: an explicit next_seq (persisted) wins over
        # the heap-derived bound, and both are lower bounds.
        derived = (max(e.seq for e in self._heap) + 1) if self._heap else 1
        self._next_seq: int = max(int(next_seq), derived)

    # -- schedule/cancel ---------------------------------------------------

    def schedule(
        self,
        at_us: int,
        priority: int,
        kind: str,
        key: str = "",
        payload: str | dict[str, Any] | None = None,
    ) -> int:
        """Insert an event; returns its ``seq`` for later cancellation."""
        event = ScheduledEvent(
            at_us=int(at_us),
            priority=int(priority),
            seq=self._next_seq,
            kind=kind,
            key=key,
            payload=canonical_payload(payload),
        )
        self._next_seq += 1
        heapq.heappush(self._heap, event)
        return event.seq

    def cancel(self, seq: int) -> None:
        """Tombstone an event; a no-op if the seq is unknown/already used."""
        self._cancelled.add(int(seq))

    # -- consumption -------------------------------------------------------

    def pop_due(self, until_us: int) -> Iterator[ScheduledEvent]:
        """Yield due events in total order, stopping at ``until_us`` (exclusive).

        Cancelled events are dropped silently. Events at or after
        ``until_us`` remain in the calendar for future days.
        """
        while self._heap:
            event = self._heap[0]
            if event.at_us >= until_us:
                break
            heapq.heappop(self._heap)
            if event.seq in self._cancelled:
                self._cancelled.discard(event.seq)
                continue
            yield event

    def peek(self) -> ScheduledEvent | None:
        """The next non-cancelled event, without popping."""
        dropped: list[ScheduledEvent] = []
        event: ScheduledEvent | None = None
        while self._heap:
            candidate = heapq.heappop(self._heap)
            dropped.append(candidate)
            if candidate.seq not in self._cancelled:
                event = candidate
                break
        for item in dropped:
            heapq.heappush(self._heap, item)
        return event

    # -- introspection -----------------------------------------------------

    def pending_count(self) -> int:
        """Number of live (non-cancelled) events, including future days."""
        return sum(1 for e in self._heap if e.seq not in self._cancelled)

    def next_seq(self) -> int:
        return self._next_seq

    def cancelled_seqs(self) -> set[int]:
        return set(self._cancelled)

    def live_events(self) -> list[ScheduledEvent]:
        return [e for e in sorted(self._heap) if e.seq not in self._cancelled]

    # -- persistence -------------------------------------------------------

    def to_frame(self) -> pl.DataFrame:
        """The full calendar (live + cancelled marker) as a typed frame.

        Tombstones for seqs no longer in the heap are pruned: they can never
        match a future event and would otherwise grow across checkpoints.
        """
        live_seqs = {e.seq for e in self._heap}
        stale = self._cancelled - live_seqs
        if stale:
            self._cancelled -= stale
        rows: list[dict[str, Any]] = []
        for event in self._heap:
            rows.append(
                {
                    "at_us": event.at_us,
                    "priority": event.priority,
                    "seq": event.seq,
                    "kind": event.kind,
                    "key": event.key,
                    "payload": event.payload,
                    "cancelled": event.seq in self._cancelled,
                }
            )
        schema = dict(_FRAME_SCHEMA)
        schema["cancelled"] = pl.Boolean
        if not rows:
            return pl.DataFrame(schema=schema)
        return pl.DataFrame(rows, schema=schema)

    @classmethod
    def from_frame(cls, frame: pl.DataFrame, next_seq: int | None = None) -> EventCalendar:
        """Rebuild a calendar from :meth:`to_frame` output (order-safe).

        ``next_seq`` restores the persisted counter; without it the max heap
        seq is used, which is wrong when the heap is empty.
        """
        heap: list[ScheduledEvent] = []
        cancelled: set[int] = set()
        if frame.height:
            for row in frame.to_dicts():
                heap.append(
                    ScheduledEvent(
                        at_us=int(row["at_us"]),
                        priority=int(row["priority"]),
                        seq=int(row["seq"]),
                        kind=str(row["kind"]),
                        key=str(row["key"]),
                        payload=str(row["payload"] or "{}"),
                    )
                )
                if row["cancelled"]:
                    cancelled.add(int(row["seq"]))
        return cls(heap=heap, cancelled=cancelled, next_seq=next_seq or 1)
