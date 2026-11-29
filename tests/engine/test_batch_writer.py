"""Batch writer tests (PLAN M2-5): content hashes, control-last, native parse-back."""

from __future__ import annotations

from datetime import UTC, date, datetime

import polars as pl
import pytest

from common.contract.batch import batch_id_for
from common.contract.columns import derived_schema
from common.defects.manifest import DEFECT_MANIFEST_SCHEMA, manifest_frame
from common.exporters.batch_writer import (
    BatchWriter,
    delivered_records,
    records_to_frame,
)
from common.exporters.storage import Storage
from tests.engine_toy.catalog import TOY_CATALOG

DAY = date(2025, 1, 10)
BATCH_ID = "TOY_20250110"
EXTRACTED = datetime(2025, 1, 11, 7, 0, tzinfo=UTC)


def _arrivals(n: int = 3) -> list[dict]:
    return [
        {
            "arrival_id": f"TOYA_{i + 1:08d}",
            "widget_id": "TOYW_00000001",
            "occurred_at": datetime(2025, 1, 10, 8 + i, 0, tzinfo=UTC),
            "recorded_at": datetime(2025, 1, 10, 8 + i, 5, tzinfo=UTC),
        }
        for i in range(n)
    ]


def test_records_to_frame_is_strict_against_undeclared_fields() -> None:
    rows = _arrivals(1)
    rows[0]["surprise"] = 1
    with pytest.raises(ValueError, match="outside the catalog"):
        records_to_frame(rows, TOY_CATALOG["arrival"])


def test_records_to_frame_types_match_catalog() -> None:
    frame = records_to_frame(_arrivals(), TOY_CATALOG["arrival"])
    schema = derived_schema(TOY_CATALOG["arrival"])
    assert dict(frame.schema) == schema


def test_delivered_records_carry_batch_columns() -> None:
    rows = delivered_records(
        _arrivals(1),
        TOY_CATALOG["arrival"],
        batch_id=BATCH_ID,
        delivery_seq=1,
        extracted_at=EXTRACTED,
    )
    assert rows[0]["_batch_id"] == BATCH_ID
    assert rows[0]["_delivery_seq"] == 1
    assert rows[0]["_extracted_at"] == EXTRACTED


def test_rewriting_same_batch_gives_identical_hashes(tmp_path):
    writer = BatchWriter(Storage(str(tmp_path)), "toy_queue")
    spec = TOY_CATALOG["arrival"]
    first = writer.write_landing(spec, _arrivals(), DAY, BATCH_ID, 1, EXTRACTED)
    second = writer.write_landing(spec, _arrivals(), DAY, BATCH_ID, 1, EXTRACTED)
    assert [e.content_hash for e in first] == [e.content_hash for e in second]
    assert [e.sha256 for e in first] == [e.sha256 for e in second]


def test_content_hash_stable_regardless_of_row_order(tmp_path):
    """Idempotency is about content: reordering rows must not change the hash."""
    from common.contract.hashing import content_hash

    assert content_hash(_arrivals()) == content_hash(list(reversed(_arrivals())))


def test_native_files_parse_back_to_catalog_schema(tmp_path):
    """CSV/NDJSON/Parquet twins all read back to the derived schema.

    Parquet is exact. Flat formats carry timestamps as ISO-Z strings and
    integers at file width, so the consumer recipe (documented in the landing
    contract) casts them back: exactly what the downstream loader does.
    """
    writer = BatchWriter(Storage(str(tmp_path)), "toy_queue")
    spec = TOY_CATALOG["arrival"]
    entries = writer.write_landing(spec, _arrivals(), DAY, BATCH_ID, 1, EXTRACTED)
    schema = derived_schema(spec)
    for entry in entries:
        path = tmp_path / entry.path
        assert path.exists()
        if entry.fmt == "parquet":
            assert dict(pl.read_parquet(path).schema) == schema
            continue
        frame = pl.read_ndjson(path) if entry.fmt == "ndjson" else pl.read_csv(path)
        casts = []
        for name, dtype in schema.items():
            if name not in frame.columns:
                continue
            if dtype == pl.Datetime("us", "UTC"):
                casts.append(pl.col(name).str.to_datetime(time_unit="us", time_zone="UTC"))
            else:
                casts.append(pl.col(name).cast(dtype))
        frame = frame.with_columns(casts).select(list(schema))
        assert dict(frame.schema) == schema, entry.fmt


def test_csv_renders_timestamps_with_z(tmp_path):
    writer = BatchWriter(Storage(str(tmp_path)), "toy_queue")
    entries = writer.write_landing(
        TOY_CATALOG["arrival"], _arrivals(), DAY, BATCH_ID, 1, EXTRACTED, also_parquet=False
    )
    text = (tmp_path / entries[0].path).read_text()
    # ISO-8601 with a Z suffix; the zero-fraction part may be trimmed.
    assert "2025-01-10T08:00:00Z" in text or "2025-01-10T08:00:00.000000Z" in text
    assert "+00:00" not in text and "+0000" not in text


def test_ground_truth_has_delivery_seq_one(tmp_path):
    writer = BatchWriter(Storage(str(tmp_path)), "toy_queue")
    spec = TOY_CATALOG["arrival"]
    entry = writer.write_ground_truth(spec, _arrivals(), DAY, BATCH_ID, EXTRACTED)
    frame = pl.read_parquet(tmp_path / entry.path)
    assert frame["_delivery_seq"].to_list() == [1, 1, 1]
    assert frame["_batch_id"].to_list() == [BATCH_ID] * 3


def test_defect_manifest_schema_identical_empty_and_populated() -> None:
    empty = manifest_frame([])
    row = {
        "defect_id": f"{BATCH_ID}-d1-001",
        "batch_id": BATCH_ID,
        "delivery_seq": 1,
        "batch_date": DAY,
        "entity": "arrival",
        "source_system": "toy_system",
        "defect_type": "duplicate",
        "pk_value": "TOYA_00000001",
        "column": None,
        "original_value": None,
        "injected_value": None,
        "details": "{}",
    }
    populated = manifest_frame([row])
    assert dict(empty.schema) == dict(populated.schema)
    assert dict(populated.schema) == DEFECT_MANIFEST_SCHEMA


def test_control_record_written_after_data_files(tmp_path):
    """No control record means no delivery (§5.4): partial writes stay invisible."""
    from common.contract import layout

    writer = BatchWriter(Storage(str(tmp_path)), "toy_queue")
    entries = writer.write_landing(TOY_CATALOG["arrival"], _arrivals(), DAY, BATCH_ID, 1, EXTRACTED)
    control_rel = layout.control_record_path(BATCH_ID, 1)
    assert not (tmp_path / control_rel).exists()
    writer.write_control(
        {
            "batch_id": BATCH_ID,
            "delivery_seq": 1,
            "entities": [writer.entity_control_entry(TOY_CATALOG["arrival"], entries)],
        }
    )
    assert (tmp_path / control_rel).exists()
    # The batch log mirrors control records append-only.
    log = (tmp_path / layout.batch_log_path()).read_text().strip().splitlines()
    assert len(log) == 1


def test_batch_id_format() -> None:
    assert batch_id_for("TOY", DAY) == "TOY_20250110"
    assert batch_id_for("HS", date(2025, 3, 14)) == "HS_20250314"


def test_naive_datetimes_normalized_to_utc() -> None:
    from common.exporters.batch_writer import _normalize_value

    naive = datetime(2025, 1, 10, 8, 0)  # noqa: DTZ001 - naive on purpose
    assert _normalize_value(naive).tzinfo is not None
