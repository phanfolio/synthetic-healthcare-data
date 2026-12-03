"""Snapshot-class telehealth tables carry source timestamps (landing contract)."""

from __future__ import annotations

import io
from datetime import timedelta
from pathlib import Path

import polars as pl
import pytest

from common.contract import layout
from common.contract.batch import batch_id_for
from common.engine.runner import ProjectRunner
from common.validation.leakage import check_batch_leakage
from tests.telehealth.test_legacy_invariants import START, _small_runner

SNAPSHOT_TABLES = [
    "provider",
    "provider_specialty",
    "provider_service",
    "state_license",
    "network_participation",
    "provider_capacity",
    "schedule_template",
]


@pytest.fixture(scope="module")
def bt(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    return _small_runner(tmp_path_factory.mktemp("snapshot-ts"), days=10)


def test_snapshot_rows_have_ordered_source_timestamps(bt: ProjectRunner) -> None:
    checked = 0
    for name in SNAPSHOT_TABLES:
        spec = bt.defn.catalog[name]
        day = START - timedelta(days=1)
        while day < START + timedelta(days=10):
            batch_id = batch_id_for("BT", day)
            rel = layout.landing_part(spec.source_system, name, day, batch_id, 1, "parquet")
            if bt.storage.exists(rel):
                frame = pl.read_parquet(io.BytesIO(bt.storage.read_bytes(rel)))
                assert frame.height > 0, (name, day)
                for column in ("source_created_at", "source_updated_at", "_extracted_at"):
                    assert frame[column].null_count() == 0, (name, column, day)
                bad = frame.filter(
                    (pl.col("source_created_at") > pl.col("source_updated_at"))
                    | (pl.col("source_updated_at") > pl.col("_extracted_at"))
                )
                assert bad.height == 0, (name, day)
                checked += 1
            day += timedelta(days=1)
    # Day 0 plus the weekly full-image resend, for every table.
    assert checked >= 2 * len(SNAPSHOT_TABLES)


def test_first_ten_batches_have_no_leakage(bt: ProjectRunner, tmp_path: Path) -> None:
    del tmp_path
    for offset in range(-1, 10):
        findings = check_batch_leakage(bt, START + timedelta(days=offset))
        assert findings == [], (offset, findings[:3])
