"""Telehealth invariants carried over from the deleted legacy suite (T-7).

The legacy one-shot pipeline's tests (``projects/behavioral_telehealth/tests/``)
are gone; ``tests/telehealth/test_telehealth_flows.py`` re-homed most of what
they checked. This file holds the invariants that were not yet covered on the
engine, built on a small fixture runner like ``tests/test_m8_verification.py``.
"""

from __future__ import annotations

import io
import itertools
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
from projects.behavioral_telehealth.model.lifecycles import APPOINTMENT
from projects.behavioral_telehealth.project import build_engine
from projects.registry import PROJECTS

REPO = Path(__file__).resolve().parents[2]
SLUG = "behavioral_telehealth"
START = date(2025, 1, 1)
DAYS = 25
THROUGH = START + timedelta(days=DAYS - 1)


def _small_runner(
    tmp_path: Path, *, model_config: str | None = None, days: int = DAYS
) -> ProjectRunner:
    """Telehealth runner on the small fixture (defects off), advanced ``days`` days."""
    info = PROJECTS[SLUG]
    run: dict[str, Any] = yaml.safe_load(info.run_yaml.read_text())
    run["model_config"] = model_config or info.small_fixture
    run["output"]["root"] = str(tmp_path / "out")
    run["simulation"]["start_date"] = START.isoformat()
    run["defects"] = {"enabled": False, "rates": {}}
    run["scenarios"] = []
    path = tmp_path / "run.yaml"
    tmp_path.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.dump(run, sort_keys=False))
    runner = ProjectRunner(info.definition(), ProjectRunConfig.from_yaml(path))
    runner.init()
    runner.advance(START + timedelta(days=days - 1))
    return runner


def _gt_all(runner: ProjectRunner, entity: str, *, allow_empty: bool = False) -> pl.DataFrame:
    """Every delivered ground-truth row of ``entity`` (day 0 through the last day)."""
    system = runner.defn.catalog[entity].source_system
    frames = []
    day = START - timedelta(days=1)
    while day <= THROUGH:
        rel = layout.ground_truth_part(system, entity, day, batch_id_for("BT", day))
        if runner.storage.exists(rel):
            frames.append(pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel))))
        day += timedelta(days=1)
    if not frames and allow_empty:
        return pl.DataFrame()
    assert frames, entity
    return pl.concat(frames, how="diagonal_relaxed")


def _latest(frame: pl.DataFrame, key: str) -> pl.DataFrame:
    return frame.sort("source_updated_at").group_by(key, maintain_order=True).last()


@pytest.fixture(scope="module")
def bt(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    return _small_runner(tmp_path_factory.mktemp("legacy-invariants"))


def test_foreign_keys_resolve_across_batches(bt: ProjectRunner) -> None:
    """Every catalog FK value exists in its parent (legacy claims/patient/clinical FKs).

    Checked over the whole run rather than per batch: a child row may arrive
    in a later batch than its parent, never before it.
    """
    checked = 0
    for name, spec in bt.defn.catalog.items():
        if spec.status != "implemented":
            continue
        for field in spec.fields:
            if not field.foreign_key:
                continue
            parent_entity, parent_field = field.foreign_key.split(".")
            parent_spec = bt.defn.catalog.get(parent_entity)
            if parent_spec is None or parent_spec.status != "implemented":
                continue
            child = _gt_all(bt, name, allow_empty=True)
            parent = _gt_all(bt, parent_entity, allow_empty=True)
            if not child.height or not parent.height:
                continue  # nothing delivered in this window to check
            values = child[field.name].drop_nulls().unique()
            known = parent[parent_field].unique()
            missing = values.filter(~values.is_in(known.implode()))
            assert missing.len() == 0, (name, field.name, missing.head(3).to_list())
            checked += 1
    assert checked > 15


def test_appointment_status_history_follows_lifecycle(bt: ProjectRunner) -> None:
    """Appointment events per appointment obey the lifecycle machine (legacy status history)."""
    events = _gt_all(bt, "appointment_event").filter(pl.col("event_type") != "checked_in")
    assert events.height > 50
    ordered = events.sort(["appointment_id", "occurred_at", "appointment_event_id"])
    for _appointment_id, group in ordered.group_by("appointment_id", maintain_order=True):
        types = group["event_type"].to_list()
        assert types[0] == APPOINTMENT.initial, types
        for before, after in itertools.pairwise(types):
            assert after in APPOINTMENT.transitions[before], types


def test_weekly_capacity_enforced(bt: ProjectRunner) -> None:
    """Live bookings per provider per week never exceed the published weekly cap."""
    capacity = (
        _gt_all(bt, "provider_capacity")
        .sort("provider_capacity_id")
        .group_by(["provider_id", "week_start"])
        .last()
        .select("provider_id", "week_start", "weekly_cap")
    )
    appointments = _latest(_gt_all(bt, "appointment"), "appointment_id").filter(
        ~pl.col("status").is_in(
            ["cancelled_patient", "cancelled_provider", "late_cancel", "rescheduled"]
        )
    )
    weekly = (
        appointments.with_columns(
            pl.col("scheduled_start").dt.date().alias("day"),
        )
        .with_columns(
            (pl.col("day") - pl.duration(days=pl.col("day").dt.weekday() - 1)).alias("week_start")
        )
        .group_by(["provider_id", "week_start"])
        .len()
    )
    joined = weekly.join(capacity, on=["provider_id", "week_start"], how="left")
    assert joined["weekly_cap"].null_count() == 0
    assert joined.filter(pl.col("len") > pl.col("weekly_cap")).height == 0


def test_completed_visits_within_provider_network_window(bt: ProjectRunner) -> None:
    """A completed visit's provider has an effective network participation on the day.

    (Patient coverage is a planned entity and not delivered yet, so the
    coverage half of the legacy check cannot be asserted on the engine.)
    """
    visits = _latest(_gt_all(bt, "appointment"), "appointment_id").filter(
        pl.col("status") == "completed"
    )
    assert visits.height > 20
    network = _gt_all(bt, "network_participation").select(
        "provider_id",
        pl.col("effective_date").alias("net_eff"),
        pl.col("termination_date").alias("net_term"),
    )
    visits = visits.with_columns(pl.col("scheduled_start").dt.date().alias("day"))
    covered = visits.join(network, on="provider_id", how="inner").filter(
        (pl.col("net_eff") <= pl.col("day"))
        & (pl.col("net_term").is_null() | (pl.col("net_term") >= pl.col("day")))
    )
    assert covered["appointment_id"].n_unique() == visits["appointment_id"].n_unique()


def test_claim_payments_bounded_by_charge(bt: ProjectRunner) -> None:
    """Paid amounts never exceed the submitted charge (legacy paid < billed)."""
    events = _gt_all(bt, "claim_event")
    submitted = (
        events.filter(pl.col("event_type") == "submitted")
        .group_by("claim_id")
        .agg(pl.col("amount").max().alias("charge"))
    )
    paid = (
        events.filter(pl.col("event_type") == "paid")
        .group_by("claim_id")
        .agg(pl.col("amount").sum().alias("paid"))
    )
    assert paid.height > 0
    joined = paid.join(submitted, on="claim_id", how="inner")
    assert joined.height == paid.height
    assert joined.filter(pl.col("paid") > pl.col("charge") + 0.01).height == 0


def test_assessment_scores_in_instrument_range(bt: ProjectRunner) -> None:
    """PHQ-9 scores are 0-27 and GAD-7 scores 0-21 (legacy clinical score range)."""
    assessments = _gt_all(bt, "assessment")
    assert assessments.height > 0
    limits = {"PHQ9": 27, "GAD7": 21}
    for instrument, upper in limits.items():
        scores = assessments.filter(pl.col("instrument") == instrument)["score"]
        if scores.len():
            assert scores.min() >= 0
            assert scores.max() <= upper


def test_provider_roster_matches_config(bt: ProjectRunner) -> None:
    """Day 0 publishes exactly the configured providers, each id once (legacy provider count)."""
    day0 = START - timedelta(days=1)
    system = bt.defn.catalog["provider"].source_system
    rel = layout.ground_truth_part(system, "provider", day0, batch_id_for("BT", day0))
    providers = pl.read_parquet(io.BytesIO(bt.storage.read_bytes(rel)))
    expected = yaml.safe_load((REPO / PROJECTS[SLUG].small_fixture).read_text())["providers"][
        "count"
    ]
    assert providers.height == expected
    assert providers["provider_id"].n_unique() == expected


def test_zero_monthly_factor_suppresses_referrals(tmp_path: Path) -> None:
    """A zero seasonality factor yields no new referrals that month (legacy seasonality)."""
    config = yaml.safe_load((REPO / PROJECTS[SLUG].small_fixture).read_text())
    config["demand"]["monthly_factors"] = [0.0] + [1.0] * 11  # January off
    cfg_path = tmp_path / "no_january.yaml"
    cfg_path.write_text(yaml.dump(config))
    quiet = _small_runner(tmp_path / "quiet", model_config=str(cfg_path), days=10)
    normal = _small_runner(tmp_path / "normal", days=10)

    def referrals_from_start(runner: ProjectRunner) -> int:
        frame = _gt_all(runner, "referral", allow_empty=True)
        if not frame.height:
            return 0
        return frame.filter(pl.col("referred_at").dt.date() >= START).height

    assert referrals_from_start(normal) > 0
    assert referrals_from_start(quiet) == 0


def test_engine_rejects_unknown_scenario_kind() -> None:
    """Unknown scenario kinds fail at engine build (legacy config-validation test)."""
    run = ProjectRunConfig.model_validate(
        {
            "project": SLUG,
            "seed": 42,
            "model_config": PROJECTS[SLUG].small_fixture,
            "simulation": {"start_date": "2025-01-01", "home_timezone": "America/New_York"},
            "scenarios": [
                {"name": "s", "kind": "no_such_kind", "magnitude": 0.5, "start": "2025-01-06"}
            ],
        }
    )
    with pytest.raises(ValueError, match="no_such_kind"):
        build_engine(run)
