"""Assumption sidecar tooling (PLAN M6-2, ADR-014).

A sidecar entry documents every **leaf** of a model config: units, meaning,
tag (`empirical|derived|simplified|hypothetical|stress`), provenance
(`source_id` from the registry or `null`) and rationale. The config-walk
test fails when any leaf lacks an entry — "no magic numbers" is checkable.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

VALID_TAGS = {"empirical", "derived", "simplified", "hypothetical", "stress"}


def load_sidecar(path: Path) -> dict[str, dict[str, Any]]:
    data = yaml.safe_load(path.read_text()) or {}
    return data.get("assumptions", {})


def walk_leaves(config: dict[str, Any], prefix: str = "") -> list[str]:
    """Every leaf path in a nested config, as dotted keys."""
    out: list[str] = []
    for key, value in config.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            out.extend(walk_leaves(value, path))
        elif isinstance(value, list):
            # Lists are leaves for registry purposes (documented as a whole).
            out.append(path)
        else:
            out.append(path)
    return out


def missing_entries(config: dict[str, Any], sidecar: dict[str, dict[str, Any]]) -> list[str]:
    leaves = walk_leaves(config)
    return [leaf for leaf in leaves if leaf not in sidecar]


def invalid_entries(sidecar: dict[str, dict[str, Any]]) -> list[str]:
    problems: list[str] = []
    for key, entry in sidecar.items():
        tag = entry.get("tag")
        if tag not in VALID_TAGS:
            problems.append(f"{key}: invalid tag {tag!r}")
        elif tag in ("empirical", "derived"):
            provenance = entry.get("provenance")
            if not provenance:
                problems.append(f"{key}: tag {tag} requires a registry source_id")
    return problems
