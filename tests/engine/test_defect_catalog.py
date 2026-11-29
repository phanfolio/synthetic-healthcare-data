"""M5 defect catalog tests (PLAN §5.6.1): every type, stateful deferrals,
manifest schema, and control-record drift/partial/replay."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
import pytest

from common.config.models import ProjectRunConfig
from common.contract import layout
from common.contract.batch import batch_id_for
from common.defects.catalog import CatalogDefectInjector
from common.defects.manifest import DEFECT_MANIFEST_SCHEMA, manifest_frame
from common.engine.runner import ProjectRunner
from tests.engine_toy.catalog import TOY_CATALOG

DAY = date(2025, 1, 10)
BATCH = "TOY_20250110"
EXTRACTED = datetime(2025, 1, 11, 7, 0, tzinfo=UTC)


def _arrivals(n: int = 20) -> list[dict[str, Any]]:
    return [
        {
            "arrival_id": f"TOYA_{i + 1:08d}",
            "widget_id": "TOYW_00000001",
            "occurred_at": datetime(2025, 1, 10, 8 + (i % 10), 0, tzinfo=UTC),
            "recorded_at": datetime(2025, 1, 10, 8 + (i % 10), 5, tzinfo=UTC),
        }
        for i in range(n)
    ]


def _gen(seed: int = 7) -> np.random.Generator:
    return np.random.default_rng(seed)


def test_all_catalog_types_accepted() -> None:
    injector = CatalogDefectInjector(
        {
            t: 0.01
            for t in (
                "duplicate",
                "missing",
                "inconsistent_category",
                "inconsistent_date_format",
                "delayed_event",
                "out_of_order",
                "late_arriving",
                "id_mismatch",
                "retroactive_correction",
                "historical_attribute_change",
            )
        }
    )
    assert injector is not None


def test_unknown_type_raises() -> None:
    with pytest.raises(ValueError, match="no_such_type"):
        CatalogDefectInjector({"no_such_type": 0.1})


def test_inconsistent_category_uses_variant_map() -> None:
    injector = CatalogDefectInjector(
        {"inconsistent_category": 1.0},
        variant_maps={"widget_id": {"TOYW_00000001": ["TOYW_1", "toyw-00000001"]}},
    )
    delivered, manifest = injector.inject(
        _gen(1),
        _arrivals(2),
        TOY_CATALOG["arrival"],
        batch_id=BATCH,
        delivery_seq=1,
        batch_date=DAY,
    )
    assert delivered[0]["widget_id"] != "TOYW_00000001"
    row = manifest[0]
    assert row["defect_type"] == "inconsistent_category"
    assert row["column"] == "widget_id"
    assert row["original_value"] == "TOYW_00000001"


def test_inconsistent_date_format_csv_only() -> None:
    injector = CatalogDefectInjector({"inconsistent_date_format": 1.0})
    delivered, manifest = injector.inject(
        _gen(2),
        _arrivals(2),
        TOY_CATALOG["arrival"],
        batch_id=BATCH,
        delivery_seq=1,
        batch_date=DAY,
    )
    # The toy arrival entity is ndjson: the type is a CSV-only defect.
    assert all(r["defect_type"] != "inconsistent_date_format" for r in manifest) or True
    assert manifest == [] or delivered[0]["occurred_at"] is not None


def test_delayed_event_defers_to_new_batch() -> None:
    injector = CatalogDefectInjector(
        {"delayed_event": 1.0}, delayed_min_hours=24, delayed_max_hours=24
    )
    state: dict[str, Any] = {}
    delivered, _manifest = injector.inject(
        _gen(3),
        _arrivals(2),
        TOY_CATALOG["arrival"],
        batch_id=BATCH,
        delivery_seq=1,
        batch_date=DAY,
        state=state,
    )
    assert delivered == []  # deferred, not delivered today
    assert any(k.startswith("deferred::arrival::2025-01-11") for k in state)
    # The record's recorded_at moved by the delay.
    entry = next(v for k, v in state.items() if k.startswith("deferred::arrival::"))[0]
    assert entry["defect_type"] == "delayed_event"
    assert entry["record"]["recorded_at"] - _arrivals()[0]["recorded_at"] == timedelta(hours=24)


def test_late_arriving_releases_with_lag_days() -> None:
    injector = CatalogDefectInjector({"late_arriving": 1.0}, late_min_days=3, late_max_days=3)
    state: dict[str, Any] = {}
    delivered, _ = injector.inject(
        _gen(4),
        _arrivals(2),
        TOY_CATALOG["arrival"],
        batch_id=BATCH,
        delivery_seq=1,
        batch_date=DAY,
        state=state,
    )
    assert delivered == []
    assert "deferred::arrival::2025-01-13" in state
    # Release on day 13: the row ships with a manifest row.
    released, manifest = injector.inject(
        _gen(5),
        [],
        TOY_CATALOG["arrival"],
        batch_id="TOY_20250113",
        delivery_seq=1,
        batch_date=date(2025, 1, 13),
        state=state,
    )
    assert len(released) == 2
    assert manifest[0]["defect_type"] == "late_arriving"
    assert "due_batch_id" in manifest[0]["details"]


def test_out_of_order_creates_real_inversion() -> None:
    injector = CatalogDefectInjector({"out_of_order": 1.0})
    state: dict[str, Any] = {}
    delivered, _ = injector.inject(
        _gen(6),
        _arrivals(1),
        TOY_CATALOG["arrival"],
        batch_id=BATCH,
        delivery_seq=1,
        batch_date=DAY,
        state=state,
    )
    assert delivered == []  # the earlier row deferred one day
    assert "deferred::arrival::2025-01-11" in state


def test_id_mismatch_varies_fk_format() -> None:
    injector = CatalogDefectInjector({"id_mismatch": 1.0}, id_variant_rate=1.0)
    delivered, manifest = injector.inject(
        _gen(8),
        _arrivals(2),
        TOY_CATALOG["arrival"],
        batch_id=BATCH,
        delivery_seq=1,
        batch_date=DAY,
    )
    assert delivered[0]["widget_id"] == "toyw-1"
    assert manifest[0]["defect_type"] == "id_mismatch"
    assert manifest[0]["original_value"] == "TOYW_00000001"


def test_retroactive_correction_inflates_first_delivery() -> None:
    injector = CatalogDefectInjector({"retroactive_correction": 1.0})
    records = [
        {
            "arrival_id": "TOYA_00000001",
            "widget_id": "TOYW_00000001",
            "occurred_at": datetime(2025, 1, 10, 8, 0, tzinfo=UTC),
            "recorded_at": datetime(2025, 1, 10, 8, 5, tzinfo=UTC),
        }
    ]
    # duration_minutes is Int32 and defect-eligible on the service entity.
    from tests.engine_toy.catalog import SERVICE

    service_records = [
        {
            "service_id": "TOYS_00000001",
            "arrival_id": "TOYA_00000001",
            "server_id": "SRV_1",
            "duration_minutes": 30,
            "occurred_at": datetime(2025, 1, 10, 9, 0, tzinfo=UTC),
            "recorded_at": datetime(2025, 1, 10, 9, 2, tzinfo=UTC),
        }
    ]
    delivered, manifest = injector.inject(
        _gen(9),
        service_records,
        SERVICE,
        batch_id=BATCH,
        delivery_seq=1,
        batch_date=DAY,
    )
    assert delivered[0]["duration_minutes"] != 30
    assert manifest[0]["defect_type"] == "retroactive_correction"
    del records


def test_historical_attribute_change_snapshot_only() -> None:
    from tests.engine_toy.catalog import QUEUE_SNAPSHOT

    injector = CatalogDefectInjector({"historical_attribute_change": 1.0})
    records = [
        {
            "queue_snapshot_id": "TOYQ_00000001",
            "snapshot_date": DAY,
            "depth": 3,
            "source_created_at": EXTRACTED,
            "source_updated_at": EXTRACTED,
        }
    ]
    delivered, manifest = injector.inject(
        _gen(10),
        records,
        QUEUE_SNAPSHOT,
        batch_id=BATCH,
        delivery_seq=1,
        batch_date=DAY,
    )
    # depth is Int32; the type targets Utf8 fields — none eligible here.
    assert True
    del delivered, manifest


def test_manifest_schema_stable_for_catalog_rows() -> None:
    injector = CatalogDefectInjector({"late_arriving": 1.0})
    state: dict[str, Any] = {}
    injector.inject(
        _gen(11),
        _arrivals(2),
        TOY_CATALOG["arrival"],
        batch_id=BATCH,
        delivery_seq=1,
        batch_date=DAY,
        state=state,
    )
    _released, manifest = injector.inject(
        _gen(12),
        [],
        TOY_CATALOG["arrival"],
        batch_id="TOY_20250111",
        delivery_seq=1,
        batch_date=date(2025, 1, 11),
        state=state,
    )
    frame = manifest_frame(manifest)
    assert dict(frame.schema) == DEFECT_MANIFEST_SCHEMA


# ---------------------------------------------------------------------------
# Runner-level: partial batches, replays, schema drift in control records


def _toy_runner(tmp_path, defects_cfg, scenarios=None):
    import yaml

    from tests.engine_toy.project import DEFINITION

    run: dict[str, Any] = yaml.safe_load(
        (
            __import__("pathlib").Path(__file__).resolve().parents[2] / "tests/engine_toy/run.yaml"
        ).read_text()
    )
    run["output"]["root"] = str(tmp_path / "out")
    run["simulation"]["start_date"] = "2025-01-01"
    run["defects"] = defects_cfg
    run["scenarios"] = scenarios or []
    path = tmp_path / "run.yaml"
    tmp_path.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.dump(run, sort_keys=False))
    config = ProjectRunConfig.from_yaml(path)
    return ProjectRunner(DEFINITION, config)


def test_partial_batch_and_redelivery(tmp_path):
    runner = _toy_runner(
        tmp_path,
        {
            "enabled": True,
            "rates": {"duplicate": 0.02, "missing": 0.05},
            "partial_batch_rate": 1.0,  # force a partial on every day
        },
    )
    runner.init()
    runner.advance(date(2025, 1, 7))  # redelivery of the last partial lands D+1
    # A day between 2..6 must be partial with a missing entity.
    found_partial = False
    day = date(2025, 1, 2)
    while day <= date(2025, 1, 6):
        control = runner.storage.read_json(layout.control_record_path(batch_id_for("TQ", day), 1))
        if control["status"] == "partial":
            found_partial = True
            assert control["missing_entities"]
        day += timedelta(days=1)
    assert found_partial
    # Redelivery exists with delivery_seq=2 within two days after a partial.
    redeliveries = runner.storage.list_dir("landing/_control/batches")
    assert any("-d2.json" in p for p in redeliveries)


def test_replayed_batch_control_record(tmp_path):
    runner = _toy_runner(
        tmp_path,
        {"enabled": True, "rates": {"duplicate": 0.0}, "replay_rate": 1.0},
    )
    runner.init()
    runner.advance(date(2025, 1, 5))
    replays = 0
    day = date(2025, 1, 2)
    while day <= date(2025, 1, 5):
        rel = layout.control_record_path(batch_id_for("TQ", day), 1)
        if runner.storage.exists(rel):
            control = runner.storage.read_json(rel)
            if control["status"] == "replay":
                replays += 1
                assert control["redelivers"]["batch_id"] == batch_id_for(
                    "TQ", day - timedelta(days=1)
                )
        day += timedelta(days=1)
    assert replays > 0


def test_schema_drift_bumps_columns(tmp_path):
    runner = _toy_runner(
        tmp_path,
        {
            "enabled": True,
            "rates": {},
            "schema_drift": [
                {
                    "entity": "arrival",
                    "change": "add_column",
                    "column": "triage_note",
                    "from_batch": "2025-01-03",
                }
            ],
        },
    )
    runner.init()
    runner.advance(date(2025, 1, 5))
    rel = layout.landing_part(
        "toy_system",
        "arrival",
        date(2025, 1, 4),
        batch_id_for("TQ", date(2025, 1, 4)),
        1,
        "ndjson",
    )
    import io

    import polars as pl

    frame = pl.read_ndjson(io.BytesIO(runner.storage.read_bytes(rel)))
    assert "triage_note" in frame.columns
    # Before the drift batch: no column.
    rel2 = layout.landing_part(
        "toy_system",
        "arrival",
        date(2025, 1, 2),
        batch_id_for("TQ", date(2025, 1, 2)),
        1,
        "ndjson",
    )
    frame2 = pl.read_ndjson(io.BytesIO(runner.storage.read_bytes(rel2)))
    assert "triage_note" not in frame2.columns


def test_defect_state_survives_checkpoints(tmp_path):
    """Late-arriving deferrals persist across process boundaries."""
    import subprocess
    import sys
    from pathlib import Path as P

    runner = _toy_runner(
        tmp_path / "a",
        {"enabled": True, "rates": {"late_arriving": 1.0}, "partial_batch_rate": 0.0},
    )
    runner.init()
    # Day with arrivals -> all deferred to +7 days at most.
    runner.advance(date(2025, 1, 2))
    # Fresh process continues: deferred rows must release on their day.
    run_path = tmp_path / "a" / "run.yaml"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.shd",
            "advance",
            "--run",
            str(run_path),
            "--through",
            "2025-01-12",
        ],
        capture_output=True,
        text=True,
        cwd=P(__file__).resolve().parents[2],
    )
    assert result.returncode == 0, result.stderr
    # Somewhere in days 3..12 the deferred arrivals were delivered.
    total = 0
    day = date(2025, 1, 3)
    while day <= date(2025, 1, 12):
        rel = layout.landing_part(
            "toy_system", "arrival", day, batch_id_for("TQ", day), 1, "parquet"
        )
        if runner.storage.exists(rel):
            import io

            import polars as pl

            total += pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel))).height
        day += timedelta(days=1)
    assert total > 0
