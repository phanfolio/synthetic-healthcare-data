from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from common.utilities.reference import ReferenceLoader, SourceEntry, SourceRegistry


def test_registry_roundtrip(tmp_path):
    registry = SourceRegistry()
    registry.add(
        SourceEntry(
            name="acs_demographics",
            url="https://data.census.gov/",
            retrieved_at=date(2026, 11, 28),
            version="2023 ACS 1-year",
            license="public domain",
            purpose="age/sex/race calibration",
        )
    )
    out = tmp_path / "registry.yaml"
    registry.to_yaml(out)
    loaded = SourceRegistry.from_yaml(out)
    assert len(loaded.sources) == 1
    assert loaded.sources[0].name == "acs_demographics"
    assert loaded.sources[0].retrieved_at == date(2026, 11, 28)


def test_registry_from_empty_or_list(tmp_path):
    empty = tmp_path / "empty.yaml"
    empty.write_text("sources: []\n")
    assert SourceRegistry.from_yaml(empty).sources == []

    as_list = tmp_path / "list.yaml"
    as_list.write_text("- name: x\n  url: http://x\n  purpose: test\n")
    assert SourceRegistry.from_yaml(as_list).sources[0].name == "x"


def test_loader_calibration(tmp_path):
    root = tmp_path / "reference_data"
    (root / "calibration").mkdir(parents=True)
    (root / "calibration" / "los.yaml").write_text("mean_days: 4.5\n")
    (root / "calibration" / "empty.yaml").write_text("")
    loader = ReferenceLoader(root)
    assert loader.calibration("los") == {"mean_days": 4.5}
    assert loader.calibration("empty") == {}


def test_loader_calibration_missing_raises(tmp_path):
    loader = ReferenceLoader(tmp_path / "reference_data")
    with pytest.raises(FileNotFoundError):
        loader.calibration("does_not_exist")


def test_loader_table_csv_and_parquet(tmp_path):
    root = tmp_path / "reference_data"
    (root / "sources").mkdir(parents=True)
    loader = ReferenceLoader(root)

    csv = pl.DataFrame({"a": [1, 2]})
    csv.write_csv(root / "sources" / "sample.csv")
    assert loader.table("sample").height == 2

    parquet = pl.DataFrame({"b": [3, 4, 5]})
    parquet.write_parquet(root / "sources" / "other.parquet")
    assert loader.table("other").height == 3
