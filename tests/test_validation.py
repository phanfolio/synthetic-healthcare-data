from __future__ import annotations

from datetime import UTC, datetime

import polars as pl

from common.schemas.dataset import DatasetSpec, FieldSpec
from common.validation.checks import (
    check_dataset_spec,
    check_non_overlapping_intervals,
    check_primary_key_unique,
    check_referential_integrity,
    check_required_fields,
    check_temporal_order,
)


def test_primary_key_unique_finds_duplicates():
    df = pl.DataFrame({"id": [1, 1, 2]})
    findings = check_primary_key_unique(df, ["id"], "t")
    assert len(findings) == 1
    assert findings[0].level == "error"
    assert check_primary_key_unique(pl.DataFrame({"id": [1, 2, 3]}), ["id"], "t") == []


def test_required_fields():
    df = pl.DataFrame({"a": [1, None, 3]})
    findings = check_required_fields(df, ["a", "missing"], "t")
    assert len(findings) == 2


def test_referential_integrity():
    parent = pl.DataFrame({"pid": [1, 2]})
    child = pl.DataFrame({"pid": [1, 2, 3, None]})
    findings = check_referential_integrity(child, "pid", parent, "pid", "t")
    # Only the non-null orphan (3) is flagged.
    assert len(findings) == 1
    assert "1 row" in findings[0].message


def test_temporal_order():
    ok = pl.DataFrame(
        {"a": [datetime(2024, 1, 1, tzinfo=UTC)], "b": [datetime(2024, 1, 2, tzinfo=UTC)]}
    )
    bad = pl.DataFrame(
        {"a": [datetime(2024, 1, 2, tzinfo=UTC)], "b": [datetime(2024, 1, 1, tzinfo=UTC)]}
    )
    assert check_temporal_order(ok, "a", "b", "t") == []
    assert len(check_temporal_order(bad, "a", "b", "t")) == 1


def test_non_overlapping_intervals():
    df = pl.DataFrame(
        {
            "bed": ["B1", "B1", "B1", "B2"],
            "start": [
                datetime(2024, 1, 1, tzinfo=UTC),
                datetime(2024, 1, 5, tzinfo=UTC),
                datetime(2024, 1, 4, tzinfo=UTC),
                datetime(2024, 1, 1, tzinfo=UTC),
            ],
            "end": [
                datetime(2024, 1, 3, tzinfo=UTC),
                datetime(2024, 1, 7, tzinfo=UTC),
                datetime(2024, 1, 6, tzinfo=UTC),
                datetime(2024, 1, 2, tzinfo=UTC),
            ],
        }
    )
    findings = check_non_overlapping_intervals(df, "bed", "start", "end", "bed")
    # After sorting, B1 intervals overlap; B2 does not.
    assert len(findings) == 1


def test_dataset_spec_passes_and_fails():
    spec = DatasetSpec(
        name="patient",
        source_system="ehr",
        fields=[
            FieldSpec(name="id", dtype="Int64", primary_key=True),
            FieldSpec(name="name", dtype="Utf8", required=True),
        ],
    )
    good = pl.DataFrame({"id": [1, 2], "name": ["a", "b"]})
    assert check_dataset_spec(good, spec) == []

    bad = pl.DataFrame({"id": [1, 1], "name": ["a", None]})
    findings = check_dataset_spec(bad, spec)
    assert any(f.check == "primary_key_unique" for f in findings)
    assert any(f.check == "required_field" for f in findings)


def test_dataset_spec_warns_on_dtype():
    spec = DatasetSpec(
        name="patient",
        source_system="ehr",
        fields=[FieldSpec(name="id", dtype="Int64", primary_key=True)],
    )
    df = pl.DataFrame({"id": [1, 2]}).cast(pl.String)
    findings = check_dataset_spec(df, spec)
    assert any(f.level == "warning" and f.check == "schema_dtype" for f in findings)
