from __future__ import annotations

from itertools import count

_counter = count(1)


def new_internal_id(prefix: str) -> str:
    """Deterministic, process-unique internal identifier.

    Internal ids are the canonical simulation key, assigned in creation order
    from a monotonic counter so that a generation run is reproducible. Source
    system external IDs are registered against them via :class:`IdentityMap`.
    """
    return f"{prefix}_{next(_counter)}"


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
