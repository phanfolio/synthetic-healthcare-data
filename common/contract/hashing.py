"""Canonical content hashing for delivered batches (PLAN M2-5).

``content_hash`` is SHA-256 over the canonical JSON serialization of the
batch's rows, sorted. It is deliberately independent of file bytes: Parquet
metadata can embed library versions, and CSV/NDJSON rendering details must
not change a batch's identity. Re-running a day must reproduce the same hash
(idempotency, ADR-006); the determinism harness (§9.2) compares these hashes
across processes.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from typing import Any


def _default(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def canonical_row_json(record: dict[str, Any]) -> str:
    """Canonical JSON for one row: sorted keys, no spaces, ISO datetimes."""
    return json.dumps(record, sort_keys=True, separators=(",", ":"), default=_default)


def content_hash(records: list[dict[str, Any]]) -> str:
    """SHA-256 over the batch's canonical rows, sorted lexicographically.

    An empty batch hashes to sha256 of the empty string, so an entity with
    zero rows on a given day still has a stable identity.
    """
    digest = hashlib.sha256()
    for row in sorted(canonical_row_json(r) for r in records):
        digest.update(row.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def file_sha256(payload: bytes) -> str:
    """SHA-256 of raw file bytes (transport checksums in control records)."""
    return hashlib.sha256(payload).hexdigest()
