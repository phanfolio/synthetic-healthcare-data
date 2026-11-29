"""Shared record→frame helpers used by every export path (CO-1).

Previously duplicated (function-for-function) in both project pipelines; moved
here so the pipeline layer shrinks and the engine's emission path has one
implementation to reuse.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

import polars as pl

if TYPE_CHECKING:  # pragma: no cover - import cycle guard, typing only
    from common.schemas.dataset import DatasetSpec


def detect_timezone(records: list[dict], spec: DatasetSpec | None) -> str | None:
    """The first tz name seen on a declared Datetime column, if any."""
    if spec is None:
        return None
    dt_cols = [f.name for f in spec.fields if f.dtype == "Datetime"]
    if not dt_cols:
        return None
    for rec in records:
        for col in dt_cols:
            value = rec.get(col)
            if isinstance(value, datetime) and value.tzinfo is not None:
                return str(value.tzinfo)
    return None


def _jsonize(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, pl.Series):
        value = value.to_list()
    return json.dumps(value, default=str)


def stringify_nested(df: pl.DataFrame) -> pl.DataFrame:
    """Serialize list/struct columns so flat formats (CSV) can represent them."""
    nested = [
        col for col, dtype in df.schema.items() if isinstance(dtype, (pl.List, pl.Struct, pl.Array))
    ]
    for col in nested:
        df = df.with_columns(pl.col(col).map_elements(_jsonize).cast(pl.Utf8).alias(col))
    return df


def normalize_gap_datetimes(records: list[dict], spec: DatasetSpec | None) -> list[dict]:
    """Resolve non-existent (DST-gap) local times by round-tripping through UTC.

    Wall-clock arithmetic in a generator can produce a tz-aware datetime whose
    local time does not exist (e.g. 02:14 during the spring-forward gap). Polars
    rejects such values, so this normalizes them to the post-transition local
    time (a no-op for already-valid datetimes).
    """
    if spec is None:
        return records
    dt_cols = [f.name for f in spec.fields if f.dtype == "Datetime"]
    if not dt_cols:
        return records
    out: list[dict] = []
    for rec in records:
        new = None
        for col in dt_cols:
            value = rec.get(col)
            if isinstance(value, datetime) and value.tzinfo is not None:
                normalized = value.astimezone(UTC).astimezone(value.tzinfo)
                if normalized != value:
                    if new is None:
                        new = dict(rec)
                    new[col] = normalized
        out.append(new if new is not None else rec)
    return out


def to_df(records: list[dict] | pl.DataFrame, spec: DatasetSpec | None = None) -> pl.DataFrame:
    """Build a typed frame from an explicit schema, tolerating unknown columns."""
    if isinstance(records, pl.DataFrame):
        return stringify_nested(records)
    schema = spec.polars_schema() if spec is not None else {}
    if not records:
        return pl.DataFrame(schema=schema)
    overrides = dict(schema)
    tz = detect_timezone(records, spec)
    if tz is not None:
        overrides = {
            k: (pl.Datetime("us", tz) if v == pl.Datetime("us") else v)
            for k, v in overrides.items()
        }
    try:
        df = pl.DataFrame(records, schema_overrides=overrides, infer_schema_length=None)
    except ValueError as exc:
        if "timezone" not in str(exc).lower():
            raise
        df = pl.DataFrame(
            normalize_gap_datetimes(records, spec),
            schema_overrides=overrides,
            infer_schema_length=None,
        )
    return stringify_nested(df)


def injectable_columns(records: list[dict]) -> list[str]:
    """Columns a ``missing`` defect may null (never identifiers, CO-9 note)."""
    if not records:
        return []
    return [k for k in records[0] if not k.endswith("_id")]


#: Explicit defect-manifest schema (CO-2 interim fix, superseded by PLAN §5.6.3
#: in M5). Every value column is Utf8 so empty and populated runs write the
#: exact same column set and types; type-specific fields are serialized into
#: the ``details`` JSON column rather than appearing as ad-hoc columns.
DEFECT_MANIFEST_SCHEMA: dict[str, pl.DataType] = {
    "defect_id": pl.Utf8,
    "entity": pl.Utf8,
    "defect_type": pl.Utf8,
    "row_key": pl.Int64,
    "column": pl.Utf8,
    "original_value": pl.Utf8,
    "injected_value": pl.Utf8,
    "details": pl.Utf8,
}


def defect_manifest_df(rows: list[dict]) -> pl.DataFrame:
    """Manifest frame with a fixed schema for empty and non-empty runs alike."""
    if not rows:
        return pl.DataFrame(schema=DEFECT_MANIFEST_SCHEMA)
    return pl.DataFrame(rows, schema=DEFECT_MANIFEST_SCHEMA, infer_schema_length=None)


def serialize_value(value: object) -> str | None:
    """Canonical string form for manifest value columns (type-stable)."""
    if value is None:
        return None
    if isinstance(value, datetime | date):
        return value.isoformat()
    return str(value)
