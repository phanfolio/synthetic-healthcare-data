"""``provider_shortage`` scenario: a keyed share of providers drops out of a window."""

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
from projects.registry import PROJECTS
from tests.telehealth.test_legacy_invariants import SLUG, START, _gt_all, _latest

DAYS = 28
WIN_START = START + timedelta(days=10)
WIN_END = START + timedelta(days=19)
SCENARIO = {
    "name": "shortage",
    "kind": "provider_shortage",
    "start": WIN_START.isoformat(),
    "end": WIN_END.isoformat(),
    "magnitude": 0.3,
}


def _runner(tmp_path: Path, scenarios: list[dict[str, Any]]) -> ProjectRunner:
    info = PROJECTS[SLUG]
    run: dict[str, Any] = yaml.safe_load(info.run_yaml.read_text())
    # Supply-bound variant of the small fixture: with the stock weekly caps the
    # network has slack, so losing providers would not change completed volume.
    model = yaml.safe_load((Path(__file__).resolve().parents[2] / info.small_fixture).read_text())
    model["providers"].update(min_weekly=3, max_weekly=5)
    model_path = tmp_path / "tight_model.yaml"
    tmp_path.mkdir(parents=True, exist_ok=True)
    model_path.write_text(yaml.dump(model, sort_keys=False))
    run["model_config"] = str(model_path)
    run["output"]["root"] = str(tmp_path / "out")
    run["simulation"]["start_date"] = START.isoformat()
    run["defects"] = {"enabled": False, "rates": {}}
    run["scenarios"] = scenarios
    path = tmp_path / "run.yaml"
    path.write_text(yaml.dump(run, sort_keys=False))
    runner = ProjectRunner(info.definition(), ProjectRunConfig.from_yaml(path))
    runner.init()
    runner.advance(START + timedelta(days=DAYS - 1))
    return runner


@pytest.fixture(scope="module")
def baseline(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    return _runner(tmp_path_factory.mktemp("shortage-base"), [])


@pytest.fixture(scope="module")
def shortage(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    return _runner(tmp_path_factory.mktemp("shortage-on"), [SCENARIO])


def _in_window(frame: pl.DataFrame, column: str) -> pl.DataFrame:
    lo = pl.lit(WIN_START).cast(pl.Datetime("us", "UTC"))
    hi = pl.lit(WIN_END + timedelta(days=1)).cast(pl.Datetime("us", "UTC"))
    return frame.filter((pl.col(column) >= lo) & (pl.col(column) < hi))


def _affected(runner: ProjectRunner) -> list[str]:
    rel = layout.latent_part("provider_shortage", WIN_START, batch_id_for("BT", WIN_START))
    latent = pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel)))
    return latent["provider_id"].to_list()


def test_latent_records_affected_share(shortage: ProjectRunner) -> None:
    affected = _affected(shortage)
    providers = _gt_all(shortage, "provider")["provider_id"].n_unique()
    assert len(affected) == len(set(affected)) == round(providers * 0.3)


def test_completed_visits_drop_in_window(baseline: ProjectRunner, shortage: ProjectRunner) -> None:
    def completed(runner: ProjectRunner) -> int:
        latest = _latest(_gt_all(runner, "appointment"), "appointment_id")
        return _in_window(latest.filter(pl.col("status") == "completed"), "scheduled_start").height

    assert completed(shortage) < completed(baseline)


def test_affected_providers_have_no_open_slots_in_window(shortage: ProjectRunner) -> None:
    affected = _affected(shortage)
    slots = _latest(_gt_all(shortage, "slot"), "slot_id").filter(
        pl.col("provider_id").is_in(affected)
    )
    window = _in_window(slots, "start_at")
    assert window.height > 0
    assert window.filter(pl.col("status").is_in(["published", "released", "held"])).height == 0
    assert window.filter(pl.col("status") == "blocked").height > 0
    # Outside the window the same providers still publish slots.
    assert slots.filter(pl.col("start_at").dt.date() > WIN_END + timedelta(days=1)).height > 0


def test_provider_cancellations_use_existing_status(shortage: ProjectRunner) -> None:
    appointments = _gt_all(shortage, "appointment")
    cancelled = _latest(appointments, "appointment_id").filter(
        pl.col("status") == "cancelled_provider"
    )
    assert cancelled.height > 0
    assert set(cancelled["provider_id"]) <= set(_affected(shortage))
    events = _gt_all(shortage, "appointment_event")
    assert events.filter(pl.col("event_type") == "cancelled_provider").height == cancelled.height


def test_batches_before_window_start_are_identical(
    baseline: ProjectRunner, shortage: ProjectRunner
) -> None:
    compared = 0
    day = START - timedelta(days=1)
    while day < WIN_START:
        batch_id = batch_id_for("BT", day)
        for name, spec in baseline.defn.catalog.items():
            rel = layout.ground_truth_part(spec.source_system, name, day, batch_id)
            if baseline.storage.exists(rel):
                assert shortage.storage.exists(rel), rel
                assert baseline.storage.read_bytes(rel) == shortage.storage.read_bytes(rel), rel
                compared += 1
        day += timedelta(days=1)
    assert compared > 100


def test_same_seed_same_scenario_is_deterministic(shortage: ProjectRunner, tmp_path: Path) -> None:
    again = _runner(tmp_path, [SCENARIO])
    assert _affected(again) == _affected(shortage)
    day: date = WIN_START + timedelta(days=3)
    rel = layout.ground_truth_part(
        shortage.defn.catalog["slot_event"].source_system,
        "slot_event",
        day,
        batch_id_for("BT", day),
    )
    assert shortage.storage.read_bytes(rel) == again.storage.read_bytes(rel)
