from __future__ import annotations

from collections.abc import MutableMapping
from datetime import UTC, datetime
from itertools import count

_counter = count(1)


def new_internal_id(prefix: str) -> str:
    """Deterministic, process-unique internal identifier.

    Internal ids are the canonical simulation key, assigned in creation order
    from a monotonic counter so that a generation run is reproducible. Source
    system external IDs are registered against them via :class:`IdentityMap`.
    """
    return f"{prefix}_{next(_counter)}"


class IdAllocator:
    """ADR-009 identifier allocator: ``<PREFIX>_<zero-padded counter>``.

    Counters live in the persisted state (``SimState.counters``), so ids are
    stable across days and processes. Processing order is total (ADR-002), so
    counter advancement is deterministic. Width is at least 8 digits.

    The counter mapping is passed by reference and mutated in place; callers
    persist it in checkpoints.
    """

    def __init__(
        self,
        counters: MutableMapping[str, int],
        counter_name: str,
        prefix: str,
        width: int = 8,
    ) -> None:
        if width < 8:
            raise ValueError("ADR-009 requires id width >= 8")
        self._counters = counters
        self._counter_name = counter_name
        self._prefix = prefix
        self._width = width

    @property
    def prefix(self) -> str:
        return self._prefix

    def peek(self) -> int:
        return self._counters.get(self._counter_name, 0)

    def next_id(self) -> str:
        n = self._counters.get(self._counter_name, 0) + 1
        self._counters[self._counter_name] = n
        # Prefix registry entries include the trailing underscore (ADR-009:
        # ``<PREFIX>_<zero-padded counter>``).
        return f"{self._prefix}{n:0{self._width}d}"


def slot_id(provider_id: str, start_utc: datetime) -> str:
    """ADR-009 content-derived slot id: ``SLOT_<provider>_<YYYYMMDDTHHMM>Z``.

    Slots are published on a rolling horizon, so a counter would depend on
    publication timing; the id is derived from content instead. The timestamp
    is the slot start instant in UTC (``Z`` marks UTC; PLAN ADR-009 writes the
    template as ``SLOT_<provider_id>_<YYYYMMDDTHHMM UTC>`` — the ``Z`` suffix
    is the machine-readable rendering of "in UTC", chosen to keep ids free of
    spaces; recorded in the execution log).
    """
    if start_utc.tzinfo is None:
        raise ValueError("slot start must be timezone-aware (UTC)")
    stamp = start_utc.astimezone(UTC).strftime("%Y%m%dT%H%M")
    return f"SLOT_{provider_id}_{stamp}Z"


class IdentityMap:
    """Bidirectional mapping between internal UUIDs and per-source-system external IDs.

    Different source systems assign their own identifiers to the same real-world
    entity; this map preserves those links explicitly rather than assuming
    unrelated datasets can be joined at the individual level.
    """

    def __init__(self) -> None:
        self._internal_to_external: dict[str, dict[str, str]] = {}
        self._external_to_internal: dict[str, dict[str, str]] = {}

    def register(self, internal_id: str, system: str, external_id: str) -> None:
        self._internal_to_external.setdefault(internal_id, {})[system] = external_id
        self._external_to_internal.setdefault(system, {})[external_id] = internal_id

    def external(self, internal_id: str, system: str) -> str | None:
        return self._internal_to_external.get(internal_id, {}).get(system)

    def internal(self, system: str, external_id: str) -> str | None:
        return self._external_to_internal.get(system, {}).get(external_id)

    def systems(self, internal_id: str) -> list[str]:
        return list(self._internal_to_external.get(internal_id, {}).keys())

    def to_dict(self) -> dict:
        return {
            "internal_to_external": self._internal_to_external,
            "external_to_internal": self._external_to_internal,
        }
