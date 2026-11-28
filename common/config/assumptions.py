from __future__ import annotations

from collections.abc import Iterator

from .models import Assumption, AssumptionTag


class AssumptionRegistry:
    """Collects simulation assumptions keyed by name, tagged by provenance."""

    def __init__(self) -> None:
        self._items: dict[str, Assumption] = {}

    def add(self, assumption: Assumption) -> None:
        if assumption.key in self._items:
            raise ValueError(f"duplicate assumption key: {assumption.key}")
        self._items[assumption.key] = assumption

    def get(self, key: str) -> Assumption:
        return self._items[key]

    def by_tag(self, tag: AssumptionTag) -> list[Assumption]:
        return [a for a in self._items.values() if a.tag == tag]

    def __iter__(self) -> Iterator[Assumption]:
        return iter(self._items.values())

    def __len__(self) -> int:
        return len(self._items)

    def model_dump(self) -> list[dict]:
        return [a.model_dump() for a in self._items.values()]
