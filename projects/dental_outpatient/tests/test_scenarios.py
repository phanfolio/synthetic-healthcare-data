"""M5 scenario tests: counterfactual baseline-vs-scenario comparisons.

Both scenarios run on the 20-day small fixture (2025-01-01 .. 2025-01-20)
with the same seed (20261202). Each test compares a baseline control run
(``scenarios: []``) against a scenario run, and asserts the *direction* of the
scenario effect at the targeted facilities while the untargeted region is
left unchanged.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import polars as pl
import yaml

from common.config.models import ProjectRunConfig
from common.contract import layout
from common.contract.batch import batch_id_for
from common.engine.runner import ProjectRunner
from common.engine.truth import materialize
from common.validation.leakage import check_no_latent_in_landing
from projects.dental_outpatient.project import DEFINITION
from projects.dental_outpatient.tests.test_org import FIXTURE, LAST, REPO, START

SEED = 20261202
ALPHA = "DFAC_00000001"
BRAVO = "DFAC_00000002"
CHARLIE = "DFAC_00000003"
NORTH_FIDS = [ALPHA, BRAVO]
SOUTH_FIDS = [CHARLIE]


def _run(root: Path, scenarios: list[dict[str, Any]], *, seed: int = SEED) -> ProjectRunner:
    run: dict[str, Any] = yaml.safe_load((REPO / "projects/dental_outpatient/run.yaml").read_text())
    run["model_config"] = FIXTURE
    run["seed"] = seed
    run["output"]["root"] = str(root / "out")
    run["simulation"]["start_date"] = START.isoformat()
    run["defects"] = {"enabled": False, "rates": {}}
    run["scenarios"] = scenarios
    root.mkdir(parents=True, exist_ok=True)
    path = root / "run.yaml"
    path.write_text(yaml.dump(run, sort_keys=False))
    runner = ProjectRunner(DEFINITION, ProjectRunConfig.from_yaml(path))
    runner.init()
    runner.advance(LAST)
    return runner


def _no_show_rate(runner: ProjectRunner, fids: list[str]) -> float:
    appts = materialize(runner, LAST, "appointment").filter(pl.col("facility_id").is_in(fids))
    done = appts.filter(pl.col("status_code").is_in(["CMP", "BRK"]))
    if done.height == 0:
        return 0.0
    return float((done["status_code"] == "BRK").mean())


def _completed(runner: ProjectRunner, fids: list[str]) -> int:
    return (
        materialize(runner, LAST, "appointment")
        .filter((pl.col("facility_id").is_in(fids)) & (pl.col("status_code") == "CMP"))
        .height
    )


def _gross_production(runner: ProjectRunner, fids: list[str]) -> int:
    encounters = materialize(runner, LAST, "encounter").filter(pl.col("facility_id").is_in(fids))
    pp = materialize(runner, LAST, "procedure_performed")
    return int(
        pp.join(encounters.select("encounter_id"), on="encounter_id")["gross_charge_cents"].sum()
    )


def _net_collections(runner: ProjectRunner, fids: list[str]) -> int:
    encounters = materialize(runner, LAST, "encounter")
    pp = materialize(runner, LAST, "procedure_performed")
    alloc = materialize(runner, LAST, "payment_allocation")
    refund = materialize(runner, LAST, "refund")

    pp_fid = pp.join(
        encounters.filter(pl.col("facility_id").is_in(fids)).select("encounter_id"),
        on="encounter_id",
    ).select("procedure_performed_id")
    collected = int(alloc.join(pp_fid, on="procedure_performed_id")["amount_cents"].sum())
    pay_at_fid = alloc.join(pp_fid, on="procedure_performed_id").select("payment_id").unique()
    refunded = int(refund.join(pay_at_fid, on="payment_id")["amount_cents"].sum())
    return collected - refunded


def _exogenous_requests(runner: ProjectRunner, fids: list[str]) -> int:
    return (
        materialize(runner, LAST, "appointment_request")
        .filter(
            (pl.col("facility_id").is_in(fids))
            & (pl.col("appointment_type").is_in(["new_patient", "urgent"]))
        )
        .height
    )


def _confirmation_share(runner: ProjectRunner, fids: list[str]) -> float:
    appts = materialize(runner, LAST, "appointment").filter(pl.col("facility_id").is_in(fids))
    if appts.height == 0:
        return 0.0
    cnf = (
        materialize(runner, LAST, "appointment_event")
        .filter(pl.col("status_code") == "CNF")
        .select("appointment_id")
        .unique()
    )
    return cnf.join(appts.select("appointment_id"), on="appointment_id").height / appts.height


def _read_latent(runner: ProjectRunner, name: str) -> pl.DataFrame:
    import io

    frames: list[pl.DataFrame] = []
    day = START - timedelta(days=1)
    while day <= LAST:
        rel = layout.latent_part(name, day, batch_id_for(runner.run.prefix, day))
        if runner.storage.exists(rel):
            frames.append(pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel))))
        day += timedelta(days=1)
    return pl.concat(frames) if frames else pl.DataFrame()


def test_regional_performance_decline_counterfactual_vs_baseline(tmp_path: Path) -> None:
    decline = [
        {
            "name": "south_decline",
            "kind": "regional_performance_decline",
            "start": "2025-01-02",
            "end": "2025-01-20",
            "magnitude": 0.40,
            "targets": {"region": "south"},
        }
    ]
    baseline = _run(tmp_path / "baseline", [])
    scenario = _run(tmp_path / "decline", decline)

    # Exogenous appointment request demand is stable under the decline.
    assert _exogenous_requests(scenario, [CHARLIE]) == _exogenous_requests(baseline, [CHARLIE])

    # Charlie (South) suffers: no-shows rise while completions and revenue fall.
    assert _no_show_rate(scenario, [CHARLIE]) > _no_show_rate(baseline, [CHARLIE])
    assert _completed(scenario, [CHARLIE]) < _completed(baseline, [CHARLIE])
    assert _gross_production(scenario, [CHARLIE]) < _gross_production(baseline, [CHARLIE])
    assert _net_collections(scenario, [CHARLIE]) < _net_collections(baseline, [CHARLIE])

    # North (alpha) is isolated: it does not suffer the South decline.
    alpha_ns_delta = _no_show_rate(scenario, [ALPHA]) - _no_show_rate(baseline, [ALPHA])
    charlie_ns_delta = _no_show_rate(scenario, [CHARLIE]) - _no_show_rate(baseline, [CHARLIE])
    assert alpha_ns_delta < charlie_ns_delta
    alpha_gross = _gross_production(scenario, [ALPHA]) / _gross_production(baseline, [ALPHA])
    charlie_gross = _gross_production(scenario, [CHARLIE]) / _gross_production(baseline, [CHARLIE])
    assert alpha_gross > charlie_gross

    # The scenario effect is recorded as latent truth and never leaks to landing.
    latent = _read_latent(scenario, "scenario_effect")
    assert latent.height > 0
    assert (latent["scenario"] == "south_decline").any()
    assert CHARLIE in latent["facility_id"].to_list()
    assert check_no_latent_in_landing(scenario) == []


def test_reminder_policy_change_reduces_no_shows_vs_baseline(tmp_path: Path) -> None:
    reminder = [
        {
            "name": "north_reminders",
            "kind": "reminder_policy_change",
            "start": "2025-01-01",
            "end": "2025-01-20",
            "magnitude": 0.60,
            "targets": {"region": "north"},
        }
    ]
    baseline = _run(tmp_path / "baseline", [])
    scenario = _run(tmp_path / "reminder", reminder)

    # Better outreach confirms more North appointments and cuts their no-shows.
    assert _confirmation_share(scenario, NORTH_FIDS) > _confirmation_share(baseline, NORTH_FIDS)
    assert _no_show_rate(scenario, NORTH_FIDS) < _no_show_rate(baseline, NORTH_FIDS)
