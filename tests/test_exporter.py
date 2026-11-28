from __future__ import annotations

import json
from datetime import date

import polars as pl

from common.exporters.exporter import Exporter
from common.exporters.manifest import (
    DatasetEntry,
    GenerationManifest,
    file_checksum,
)


def test_exporter_writes_and_roundtrips(tmp_path):
    exporter = Exporter(root=tmp_path, project="behavioral_telehealth")
    df = pl.DataFrame({"id": [1, 2, 3], "name": ["a", "b", "c"]})
    paths = exporter.write("source", "ehr", "patient", df, formats=("parquet", "csv"))
    assert len(paths) == 2
    for p in paths:
        assert p.exists()
    parquet_path = exporter.path_for("source", "ehr", "patient", "parquet")
    assert pl.read_parquet(parquet_path).height == 3


def test_exporter_writes_records(tmp_path):
    exporter = Exporter(root=tmp_path, project="hospital_system")
    records = [{"event_id": "E1", "a": 1}, {"event_id": "E2", "a": 2}]
    path = exporter.write_records("ground_truth", "adt", "event", records, fmt="ndjson")
    assert path.exists()
    lines = path.read_text().strip().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["event_id"] == "E1"


def test_manifest_roundtrip(tmp_path):
    manifest = GenerationManifest(
        project="behavioral_telehealth",
        run_id="run-1",
        seed=42,
        config_hash="abc",
        period_start=date(2024, 1, 1),
        period_end=date(2024, 12, 31),
    )
    manifest.add_dataset(
        DatasetEntry(
            name="patient",
            source_system="ehr",
            category="source",
            format="parquet",
            record_count=3,
            checksum="deadbeef",
        )
    )
    out = tmp_path / "manifest.json"
    manifest.write(out)
    data = json.loads(out.read_text())
    assert data["project"] == "behavioral_telehealth"
    assert data["datasets"][0]["record_count"] == 3


def test_file_checksum(tmp_path):
    f = tmp_path / "x.txt"
    f.write_text("hello world")
    assert file_checksum(f) == file_checksum(f)
    f.write_text("different")
    assert file_checksum(f) != "deadbeef"
