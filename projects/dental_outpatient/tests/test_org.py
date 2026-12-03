"""M1 tests: organization, reference data and budget targets.

The small fixture (tests/fixtures/dental_small.yaml) fires every M1 change
path inside a 20-day run starting 2025-01-01: a location announced on 01-06
and opened on 01-13, a region reassignment published on 01-10 (effective
01-15) and the 2026 budget published on 01-10.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

import polars as pl
import pytest
import yaml

from common.config.models import ProjectRunConfig
from common.engine.runner import ProjectRunner
from common.engine.truth import materialize
from common.validation.leakage import check_batch_leakage
from projects.dental_outpatient.catalog import DENTAL_CATALOG
from projects.dental_outpatient.config.models import validate_params
from projects.dental_outpatient.model.org import holidays_for_year
from projects.dental_outpatient.project import DEFINITION

REPO = Path(__file__).resolve().parents[3]
FIXTURE = "tests/fixtures/dental_small.yaml"
START = date(2025, 1, 1)
LAST = date(2025, 1, 20)


def _runner(root: Path, *, seed: int = 20261202) -> ProjectRunner:
    run: dict[str, Any] = yaml.safe_load((REPO / "projects/dental_outpatient/run.yaml").read_text())
    run["model_config"] = FIXTURE
    run["seed"] = seed
    run["output"]["root"] = str(root / "out")
    run["simulation"]["start_date"] = START.isoformat()
    run["defects"] = {"enabled": False, "rates": {}}
    root.mkdir(parents=True, exist_ok=True)
    path = root / "run.yaml"
    path.write_text(yaml.dump(run, sort_keys=False))
    runner = ProjectRunner(DEFINITION, ProjectRunConfig.from_yaml(path))
    runner.init()
    runner.advance(LAST)
    return runner


@pytest.fixture(scope="module")
def runner(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    return _runner(tmp_path_factory.mktemp("dental"))


def _truth(runner: ProjectRunner, entity: str, as_of: date = LAST) -> pl.DataFrame:
    return materialize(runner, as_of, entity)


def _fid(index: int) -> str:
    return f"DFAC_{index:08d}"


# ---------------------------------------------------------------------------
# keys


def test_primary_keys_unique_and_foreign_keys_resolve(runner: ProjectRunner) -> None:
    frames = {name: _truth(runner, name) for name in DENTAL_CATALOG}
    for name, spec in DENTAL_CATALOG.items():
        frame = frames[name]
        assert frame.height, f"{name}: no rows"
        pk = spec.primary_keys()[0]
        assert frame[pk].n_unique() == frame.height, f"{name}: duplicate {pk}"
        for keys in spec.unique_keys:
            assert frame.select(keys).unique().height == frame.height, f"{name}: dup {keys}"
        for column, target in spec.foreign_keys():
            entity, field = target.split(".")
            values = set(frame[column].drop_nulls().to_list())
            missing = values - set(frames[entity][field].to_list())
            assert not missing, f"{name}.{column}: dangling {sorted(missing)[:3]}"


def test_no_leakage_in_any_batch(runner: ProjectRunner) -> None:
    day = START - timedelta(days=1)
    while day <= LAST:
        findings = check_batch_leakage(runner, day)
        assert not findings, [f"{day}: {f.message}" for f in findings]
        day += timedelta(days=1)


# ---------------------------------------------------------------------------
# facility lifecycle


def test_new_location_is_announced_then_opens(runner: ProjectRunner) -> None:
    delta = _fid(4)
    before = _truth(runner, "facility", date(2025, 1, 5))
    assert delta not in before["facility_id"].to_list()

    planned = _truth(runner, "facility", date(2025, 1, 10)).filter(pl.col("facility_id") == delta)
    assert planned["status"].to_list() == ["planned"]
    assert planned["opening_date"].to_list() == [date(2025, 1, 13)]

    opened = _truth(runner, "facility").filter(pl.col("facility_id") == delta)
    assert opened["status"].to_list() == ["open"]
    # The update keeps the original creation instant.
    assert opened["source_created_at"][0] == planned["source_created_at"][0]
    assert opened["source_updated_at"][0] > opened["source_created_at"][0]


def test_existing_locations_open_on_day_zero(runner: ProjectRunner) -> None:
    day0 = _truth(runner, "facility", START - timedelta(days=1))
    assert sorted(day0["facility_id"].to_list()) == [_fid(1), _fid(2), _fid(3)]
    assert set(day0["status"].to_list()) == {"open"}


def test_hours_exist_for_every_location(runner: ProjectRunner) -> None:
    hours = _truth(runner, "facility_hours")
    per_facility = hours.group_by("facility_id").len()
    counts = dict(zip(per_facility["facility_id"], per_facility["len"], strict=True))
    # standard profile = 5 weekdays; saturday profile = 6.
    assert counts == {_fid(1): 5, _fid(2): 6, _fid(3): 5, _fid(4): 6}
    assert (hours["open_time"] < hours["close_time"]).all()


# ---------------------------------------------------------------------------
# region assignments (effective-dated)


def test_region_reassignment_closes_old_interval(runner: ProjectRunner) -> None:
    rows = _truth(runner, "facility_region_assignment").sort("effective_from")
    bravo = rows.filter(pl.col("facility_id") == _fid(2))
    assert bravo.height == 2
    old, new = bravo.to_dicts()
    assert old["region_id"] == "DREG_00000001"
    assert old["effective_to"] == date(2025, 1, 14)
    assert new["region_id"] == "DREG_00000002"
    assert new["effective_from"] == date(2025, 1, 15)
    assert new["effective_to"] is None


def test_assignment_intervals_do_not_overlap(runner: ProjectRunner) -> None:
    rows = _truth(runner, "facility_region_assignment")
    for (fid,), group in rows.group_by("facility_id"):
        ordered = group.sort("effective_from").to_dicts()
        open_ended = [r for r in ordered if r["effective_to"] is None]
        assert len(open_ended) == 1, f"{fid}: exactly one current assignment"
        for prev, nxt in pairwise(ordered):
            assert prev["effective_to"] is not None
            assert prev["effective_to"] < nxt["effective_from"], fid


def test_reassignment_is_published_ahead_of_effective_date(runner: ProjectRunner) -> None:
    before = _truth(runner, "facility_region_assignment", date(2025, 1, 9))
    assert before.filter(pl.col("facility_id") == _fid(2)).height == 1
    published = _truth(runner, "facility_region_assignment", date(2025, 1, 10))
    assert published.filter(pl.col("facility_id") == _fid(2)).height == 2


# ---------------------------------------------------------------------------
# targets


def test_target_grain_is_unique_and_units_match(runner: ProjectRunner) -> None:
    targets = _truth(runner, "location_target")
    keys = ["facility_id", "metric_code", "period_start"]
    assert targets.select(keys).unique().height == targets.height
    money = targets.filter(pl.col("metric_code").is_in(["gross_production", "net_collections"]))
    assert set(money["unit"].to_list()) == {"usd_cents"}
    assert (targets["target_value"] > 0).all()


def test_next_year_budget_appears_on_publish_date(runner: ProjectRunner) -> None:
    before = _truth(runner, "location_target", date(2025, 1, 9))
    after = _truth(runner, "location_target")
    assert before.filter(pl.col("period_start") >= date(2026, 1, 1)).height == 0
    fy26 = after.filter(pl.col("period_start") >= date(2026, 1, 1))
    assert set(fy26["budget_version"].to_list()) == {"FY2026-v1"}
    # Every location known on the publish date gets 12 months x 4 metrics.
    assert fy26.height == 4 * 12 * 4


def test_new_location_targets_ramp_and_are_an_amendment(runner: ProjectRunner) -> None:
    visits = _truth(runner, "location_target").filter(
        (pl.col("facility_id") == _fid(4)) & (pl.col("metric_code") == "completed_visits")
    )
    fy25 = visits.filter(pl.col("period_start") < date(2026, 1, 1)).sort("period_start")
    assert set(fy25["budget_version"].to_list()) == {"FY2025-v1.1"}
    assert fy25["period_start"][0] == date(2025, 1, 1)  # opening month
    jan, dec = fy25["target_value"][0], fy25["target_value"][-1]
    assert jan < dec * 0.6, "first month should reflect ramp-up"


def test_collections_target_follows_planned_ratio(runner: ProjectRunner) -> None:
    wide = (
        _truth(runner, "location_target")
        .pivot(on="metric_code", index=["facility_id", "period_start"], values="target_value")
        .with_columns((pl.col("gross_production") * 0.68).round().cast(pl.Int64).alias("expected"))
    )
    assert (wide["net_collections"] == wide["expected"]).all()
    assert (wide["gross_production"] == wide["completed_visits"] * 32000).all()


# ---------------------------------------------------------------------------
# reference data


def test_fee_schedule_matches_payer_rules(runner: ProjectRunner) -> None:
    def business(entity: str) -> pl.DataFrame:
        return _truth(runner, entity).select(DENTAL_CATALOG[entity].field_names())

    fees = business("fee_schedule")
    procedures = business("procedure")
    payers = business("payer")
    assert fees.height == procedures.height * payers.height
    joined = fees.join(procedures, on="procedure_id").join(payers, on="payer_id")
    crown_mcd = joined.filter(
        (pl.col("procedure_code") == "PRS-01") & (pl.col("financial_class") == "MCD")
    )
    assert crown_mcd["is_covered"].to_list() == [False]
    assert crown_mcd["allowed_amount_cents"].to_list() == [0]
    cash = joined.filter(pl.col("financial_class") == "CASH")
    assert (cash["allowed_amount_cents"] == cash["list_fee_cents"]).all()


def test_holiday_observed_rules() -> None:
    keys = ["new_years_day", "independence_day", "thanksgiving", "christmas_day"]
    days = dict(holidays_for_year(2026, keys))
    assert date(2026, 7, 3) in days  # July 4 2026 is a Saturday
    assert date(2026, 11, 26) in days  # 4th Thursday of November
    assert date(2026, 12, 25) in days


# ---------------------------------------------------------------------------
# determinism and config validation


def test_same_seed_reproduces_targets(runner: ProjectRunner, tmp_path: Path) -> None:
    again = _runner(tmp_path / "again")
    a = _truth(runner, "location_target").sort("location_target_id")
    b = _truth(again, "location_target").sort("location_target_id")
    cols = ["location_target_id", "facility_id", "metric_code", "period_start", "target_value"]
    assert a.select(cols).equals(b.select(cols))


def test_unknown_region_fails_validation() -> None:
    params = yaml.safe_load((REPO / FIXTURE).read_text())
    params["organization"]["facilities"][0]["region"] = "nowhere"
    with pytest.raises(ValueError, match="unknown region"):
        validate_params(params)


def test_unknown_scenario_kind_fails_engine_build(tmp_path: Path) -> None:
    run = yaml.safe_load((REPO / "projects/dental_outpatient/run.yaml").read_text())
    run["output"]["root"] = str(tmp_path / "out")
    run["scenarios"] = [{"name": "x", "kind": "not_a_kind", "start": "2025-06-01"}]
    path = tmp_path / "run.yaml"
    path.write_text(yaml.dump(run, sort_keys=False))
    with pytest.raises(ValueError):
        DEFINITION.build_engine(ProjectRunConfig.from_yaml(path))


def test_master_data_written_in_business_hours(runner: ProjectRunner) -> None:
    facility = _truth(runner, "facility")
    hours = {
        ts.astimezone(UTC).hour
        for ts in facility["source_updated_at"].to_list()
        if isinstance(ts, datetime)
    }
    # 08:00 America/Chicago in January is 14:00 UTC.
    assert hours == {14}
