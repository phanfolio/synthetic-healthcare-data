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
    """Detect interval overlaps within the same entity (e.g. one bed, two patients).

    Vectorized: sort by ``[entity, start]``, then compare each row's start against
    the running maximum end of the entity's earlier rows. Tracking the maximum end
    (rather than only the immediately preceding row's end) also catches intervals
    nested inside an earlier, wider interval.
    """
    if df.height == 0:
        return []
    for col in (entity_col, start_col, end_col):
        if col not in df.columns:
            return []
    ordered = df.filter(pl.col(start_col).is_not_null() & pl.col(end_col).is_not_null()).sort(
        [entity_col, start_col]
    )
    if ordered.height == 0:
        return []
    ordered = ordered.with_columns(prev_max=pl.col(end_col).cum_max().shift(1).over(entity_col))
    overlaps = ordered.filter(
        pl.col("prev_max").is_not_null() & (pl.col(start_col) < pl.col("prev_max"))
    )
    if overlaps.height == 0:
        return []
    examples = overlaps[entity_col].unique().head(5).to_list()
    return [
        Finding(
            level="error",
            check="non_overlapping_intervals",
            entity=entity,
            message=(
                f"{overlaps.height} overlapping interval(s) within {entity_col!r}; "
                f"examples: {examples}"
            ),
        )
    ]


def check_parent_column_match(
    df: pl.DataFrame,
    col: str,
    parent_df: pl.DataFrame,
    join_key: str,
    parent_col: str,
    entity: str,
) -> list[Finding]:
    """Cross-table consistency: every joined row must satisfy ``df[col] == parent[parent_col]``.

    ``df`` is joined to ``parent_df`` on ``join_key`` (present in both). Rows whose
    ``col`` disagrees with the parent's ``parent_col`` are reported. Missing
    columns and empty inputs are skipped defensively so generators can evolve.
    """
    if col not in df.columns or join_key not in df.columns:
        return []
    if parent_col not in parent_df.columns or join_key not in parent_df.columns:
        return []
    if df.height == 0 or parent_df.height == 0:
        return []
    parent = (
        parent_df.select([join_key, parent_col])
        .rename({parent_col: "__parent_col"})
        .unique(subset=[join_key])
    )
    joined = df.join(parent, on=join_key, how="inner")
    bad = joined.filter(pl.col(col) != pl.col("__parent_col"))
    if bad.height:
        return [
            Finding(
                level="error",
                check="column_consistency",
                entity=entity,
                message=(
                    f"{bad.height} row(s) where {col!r} disagrees with the parent's {parent_col!r}"
                ),
            )
        ]
    return []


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


def check_occupancy(
    assignments: pl.DataFrame,
    num_beds: int,
    period_hours: float,
    target: float,
    tolerance: float,
    entity: str,
) -> list[Finding]:
    """Statistical check: flag bed occupancy that deviates from a target."""
    if assignments.height == 0 or num_beds <= 0 or period_hours <= 0:
        return []
    durations = assignments.select(
        (pl.col("discharged_at") - pl.col("admitted_at")).dt.total_hours().alias("h")
    ).drop_nulls()
    if durations.height == 0:
        return []
    occupied = float(durations["h"].sum())
    occupancy = occupied / (num_beds * period_hours)
    if abs(occupancy - target) > tolerance:
        return [
            Finding(
                level="warning",
                check="occupancy",
                entity=entity,
                message=(
                    f"occupancy {occupancy:.2f} vs target {target:.2f} (tolerance {tolerance})"
                ),
            )
        ]
    return []
