"""Snapshot-class hospital tables carry source timestamps (landing contract)."""

from __future__ import annotations

import io
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest
import yaml

from common.config.models import ProjectRunConfig
from common.contract import layout
from common.contract.batch import batch_id_for
from common.engine.runner import ProjectRunner
from common.validation.leakage import check_batch_leakage
from projects.registry import PROJECTS

REPO = Path(__file__).resolve().parents[2]
START = date(2025, 1, 1)
DAYS = 15
SNAPSHOT_TABLES = [
    "facility",
    "department",
    "bed",
    "employee",
    "employee_qualification",
]


@pytest.fixture(scope="module")
def runner(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    tmp_path = tmp_path_factory.mktemp("snapshot_ts")
    run: dict[str, Any] = yaml.safe_load((REPO / "projects/hospital_system/run.yaml").read_text())
    run["model_config"] = PROJECTS["hospital_system"].small_fixture
    run["output"]["root"] = str(tmp_path / "out")
    run["simulation"]["start_date"] = START.isoformat()
    run["defects"] = {"enabled": False, "rates": {}}
    run["scenarios"] = []
    path = tmp_path / "run.yaml"
    path.write_text(yaml.dump(run, sort_keys=False))
    built = ProjectRunner(
        PROJECTS["hospital_system"].definition(), ProjectRunConfig.from_yaml(path)
    )
    built.init()
    built.advance(START + timedelta(days=DAYS - 1))
    return built


def _batch_days() -> list[date]:
    return [START - timedelta(days=1) + timedelta(days=i) for i in range(DAYS + 1)]


def _frames(runner: ProjectRunner, table: str) -> list[tuple[date, pl.DataFrame]]:
    spec = runner.defn.catalog[table]
    out = []
    for day in _batch_days():
        batch_id = batch_id_for(runner.run.prefix, day)
        rel = layout.landing_part(spec.source_system, table, day, batch_id, 1, "parquet")
        if runner.storage.exists(rel):
            out.append((day, pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel)))))
    return out


@pytest.mark.parametrize("table", SNAPSHOT_TABLES)
def test_snapshot_rows_have_ordered_timestamps(runner: ProjectRunner, table: str) -> None:
    frames = _frames(runner, table)
    # Day 0 plus at least two weekly snapshot weekdays inside the window.
    assert len(frames) >= 3
    pk = runner.defn.catalog[table].primary_keys()
    first_created: dict[tuple[Any, ...], Any] = {}
    for _day, frame in frames:
        assert frame.height
        assert frame["source_created_at"].null_count() == 0
        assert frame["source_updated_at"].null_count() == 0
        assert frame.filter(pl.col("source_created_at") > pl.col("source_updated_at")).height == 0
        assert frame.filter(pl.col("source_updated_at") > pl.col("_extracted_at")).height == 0
        for row in frame.select([*pk, "source_created_at"]).iter_rows():
            key, created = tuple(row[:-1]), row[-1]
            # Resends keep the original created value.
            assert first_created.setdefault(key, created) == created


def test_no_implemented_entity_or_snapshot_table_lacks_timestamps(runner: ProjectRunner) -> None:
    for name, spec in runner.defn.catalog.items():
        if spec.status != "implemented" or spec.load_class.value not in ("entity", "snapshot"):
            continue
        for _day, frame in _frames(runner, name):
            assert frame["source_created_at"].null_count() == 0, name
            assert frame["source_updated_at"].null_count() == 0, name


def test_no_leakage_in_any_batch(runner: ProjectRunner) -> None:
    for day in _batch_days():
        assert check_batch_leakage(runner, day) == []
