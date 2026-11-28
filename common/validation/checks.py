from __future__ import annotations

from typing import Literal

import polars as pl
from pydantic import BaseModel

from common.schemas.dataset import DatasetSpec


class Finding(BaseModel):
    """A single validation finding, leveled error or warning."""

    level: Literal["error", "warning"]
    check: str
    entity: str
    message: str


def check_primary_key_unique(df: pl.DataFrame, pk_cols: list[str], entity: str) -> list[Finding]:
    if not pk_cols:
        return []
    counts = df.group_by(pk_cols).len()
    dup = counts.filter(pl.col("len") > 1)
    if dup.height:
        extra_rows = int(dup["len"].sum() - dup.height)
        return [
            Finding(
                level="error",
                check="primary_key_unique",
                entity=entity,
                message=f"{extra_rows} duplicate row(s) on primary key {pk_cols}",
            )
        ]
    return []


def check_required_fields(df: pl.DataFrame, required_cols: list[str], entity: str) -> list[Finding]:
    findings: list[Finding] = []
    for col in required_cols:
        if col not in df.columns:
            findings.append(
                Finding(
                    level="error",
                    check="required_field",
                    entity=entity,
                    message=f"missing required column {col!r}",
                )
            )
            continue
        n_nulls = df[col].null_count()
        if n_nulls:
            findings.append(
                Finding(
                    level="error",
                    check="required_field",
                    entity=entity,
                    message=f"column {col!r} has {n_nulls} null(s)",
                )
            )
    return findings


def check_referential_integrity(
    df: pl.DataFrame,
    fk_col: str,
    parent_df: pl.DataFrame,
    parent_key: str,
    entity: str,
) -> list[Finding]:
    if fk_col not in df.columns:
        return [
            Finding(
                level="error",
                check="referential_integrity",
                entity=entity,
                message=f"missing foreign key column {fk_col!r}",
            )
        ]
    parent_ids = parent_df[parent_key].drop_nulls().to_list()
    orphans = df.filter(~pl.col(fk_col).is_in(parent_ids) & pl.col(fk_col).is_not_null())
    if orphans.height:
        return [
            Finding(
                level="error",
                check="referential_integrity",
                entity=entity,
                message=(
                    f"{orphans.height} row(s) in {fk_col!r} reference missing {parent_key!r} values"
                ),
            )
        ]
    return []


def check_temporal_order(
    df: pl.DataFrame, before_col: str, after_col: str, entity: str
) -> list[Finding]:
    if before_col not in df.columns or after_col not in df.columns:
        return []
    bad = df.filter(pl.col(before_col) > pl.col(after_col))
    if bad.height:
        return [
            Finding(
                level="error",
                check="temporal_order",
                entity=entity,
                message=(f"{bad.height} row(s) where {before_col!r} is after {after_col!r}"),
            )
        ]
    return []


def check_non_overlapping_intervals(
    df: pl.DataFrame,
    entity_col: str,
    start_col: str,
    end_col: str,
    entity: str,
) -> list[Finding]:
    """Detect interval overlaps within the same entity (e.g. one bed, two patients)."""
    if df.height == 0:
        return []
    findings: list[Finding] = []
    ordered = df.sort([entity_col, start_col])
    prev_entity = None
    prev_end = None
    for row in ordered.iter_rows(named=True):
        eid = row[entity_col]
        start = row[start_col]
        end = row[end_col]
        if eid == prev_entity and start < prev_end:
            findings.append(
                Finding(
                    level="error",
                    check="non_overlapping_intervals",
                    entity=entity,
                    message=f"overlapping interval for {entity_col}={eid!r}",
                )
            )
        prev_entity = eid
        prev_end = end
    return findings


_EXPECTED_BASES: dict[str, set[str]] = {
    "Utf8": {"String", "Utf8"},
    "String": {"String", "Utf8"},
    "Int64": {"Int64"},
    "Int32": {"Int32"},
    "UInt32": {"UInt32"},
    "UInt64": {"UInt64"},
    "Float64": {"Float64"},
    "Boolean": {"Boolean"},
    "Datetime": {"Datetime"},
    "Date": {"Date"},
}


def _dtype_matches(actual: pl.DataType, expected: str) -> bool:
    base = str(actual).split("(", 1)[0]
    return base in _EXPECTED_BASES.get(expected, {expected})


def check_dataset_spec(df: pl.DataFrame, spec: DatasetSpec) -> list[Finding]:
    """Structural check of a DataFrame against a :class:`DatasetSpec`."""
    findings: list[Finding] = []
    entity = spec.name
    missing = [f.name for f in spec.fields if f.name not in df.columns]
    if missing:
        findings.append(
            Finding(
                level="error",
                check="schema_columns",
                entity=entity,
                message=f"missing columns: {missing}",
            )
        )
    for f in spec.fields:
        if f.name not in df.columns:
            continue
        if not _dtype_matches(df.schema[f.name], f.dtype):
            findings.append(
                Finding(
                    level="warning",
                    check="schema_dtype",
                    entity=entity,
                    message=(f"column {f.name!r} has type {df.schema[f.name]}, expected {f.dtype}"),
                )
            )
    findings += check_required_fields(df, spec.required_fields(), entity)
    findings += check_primary_key_unique(df, spec.primary_keys(), entity)
    return findings


def check_mean_within_tolerance(
    df: pl.DataFrame,
    column: str,
    expected: float,
    tolerance: float,
    entity: str,
) -> list[Finding]:
    """Statistical check: flag a column whose mean deviates from a benchmark."""
    if column not in df.columns or df.height == 0:
        return []
    actual = df[column].drop_nulls().mean()
    if actual is None:
        return []
    if abs(float(actual) - expected) > tolerance:
        return [
            Finding(
                level="warning",
                check="statistical_mean",
                entity=entity,
                message=(
                    f"column {column!r} mean {float(actual):.3f} deviates from "
                    f"expected {expected} by more than {tolerance}"
                ),
            )
        ]
    return []
