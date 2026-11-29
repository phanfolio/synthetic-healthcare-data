"""Defect manifest schema (PLAN §5.6.3), always written, even when empty."""

from __future__ import annotations

import polars as pl

#: The explicit manifest schema; identical for empty and populated batches.
DEFECT_MANIFEST_SCHEMA: dict[str, object] = {
    "defect_id": pl.Utf8,  # <batch_id>-d<seq>-<n>
    "batch_id": pl.Utf8,
    "delivery_seq": pl.Int32,
    "batch_date": pl.Date,
    "entity": pl.Utf8,
    "source_system": pl.Utf8,
    "defect_type": pl.Utf8,
    "pk_value": pl.Utf8,  # the row's PK as delivered *before* id_mismatch
    "column": pl.Utf8,  # nullable
    "original_value": pl.Utf8,  # canonical string form, nullable
    "injected_value": pl.Utf8,  # canonical string form, nullable
    "details": pl.Utf8,  # canonical JSON of type-specific fields
}


def manifest_frame(rows: list[dict]) -> pl.DataFrame:
    """Manifest rows as a typed frame; empty rows keep the schema."""
    if not rows:
        return pl.DataFrame(schema=DEFECT_MANIFEST_SCHEMA)  # type: ignore[arg-type]
    return pl.DataFrame(rows, schema=DEFECT_MANIFEST_SCHEMA, infer_schema_length=None)
