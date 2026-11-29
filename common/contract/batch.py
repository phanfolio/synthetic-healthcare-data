"""Batch control records (PLAN §5.4).

The control record is the ``_SUCCESS`` of a delivery: consumers treat a
delivery as present only once its control record exists, so it is always
written last. The record carries the batch identity, window, per-entity file
inventory with checksums and content hashes, and delivery status
(complete/partial/replay).
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from common.contract.hashing import file_sha256

#: Bumped when the delivered schema of any entity changes (schema drift).
SCHEMA_VERSION = 1


def batch_id_for(prefix: str, batch_date: date) -> str:
    """``<PROJ>_<YYYYMMDD>`` logical batch id (HS_20250314, BT_20250314)."""
    return f"{prefix}_{batch_date.strftime('%Y%m%d')}"


def batch_window(
    batch_date: date, window_start: datetime, window_end: datetime, extracted_at: datetime
) -> dict[str, str]:
    return {
        "batch_date": batch_date.isoformat(),
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "extracted_at": extracted_at.isoformat(),
    }


def build_control_record(
    *,
    batch_id: str,
    delivery_seq: int,
    batch_date: date,
    project: str,
    window_start: datetime,
    window_end: datetime,
    extracted_at: datetime,
    status: str,
    engine_version: str,
    config_hash: str,
    catalog_hash: str,
    seed: int,
    entities: list[dict[str, Any]],
    missing_entities: list[str] | None = None,
    redelivers: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A §5.4 control record as a plain dict (JSON-serializable)."""
    record: dict[str, Any] = {
        "batch_id": batch_id,
        "delivery_seq": delivery_seq,
        "batch_date": batch_date.isoformat(),
        "project": project,
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "extracted_at": extracted_at.isoformat(),
        "status": status,
        "engine_version": engine_version,
        "config_hash": config_hash,
        "catalog_hash": catalog_hash,
        "seed": seed,
        "schema_version": SCHEMA_VERSION,
        "entities": entities,
        "missing_entities": missing_entities or [],
        "redelivers": redelivers,
    }
    return record


def dumps_control(record: dict[str, Any]) -> str:
    """Canonical JSON text for a control record."""
    return json.dumps(record, sort_keys=True, separators=(",", ":"))


def control_checksum(payload: bytes) -> str:
    return file_sha256(payload)
