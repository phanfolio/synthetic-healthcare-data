from __future__ import annotations

from typing import Any


class StateStore:
    """In-memory current-state projection keyed by (entity_type, entity_id).

    The event log is the canonical history; this store holds the *current* state
    of each entity so business rules can be evaluated against a snapshot.
    """

    def __init__(self) -> None:
        self._entities: dict[str, dict[str, dict[str, Any]]] = {}

    def put(self, entity_type: str, entity_id: str, state: dict[str, Any]) -> None:
        self._entities.setdefault(entity_type, {})[entity_id] = state

    def get(self, entity_type: str, entity_id: str) -> dict[str, Any] | None:
        return self._entities.get(entity_type, {}).get(entity_id)

    def all(self, entity_type: str) -> dict[str, dict[str, Any]]:
        return dict(self._entities.get(entity_type, {}))

    def entity_types(self) -> list[str]:
        return list(self._entities.keys())

    def remove(self, entity_type: str, entity_id: str) -> None:
        bucket = self._entities.get(entity_type)
        if bucket is not None:
            bucket.pop(entity_id, None)

    def snapshot(self) -> dict[str, dict[str, dict[str, Any]]]:
        """Deep-ish copy suitable for checkpointing."""
        return {
            etype: {eid: dict(state) for eid, state in bucket.items()}
            for etype, bucket in self._entities.items()
        }

    def restore(self, snapshot: dict[str, dict[str, dict[str, Any]]]) -> None:
        self._entities = {
            etype: {eid: dict(state) for eid, state in bucket.items()}
            for etype, bucket in snapshot.items()
        }
