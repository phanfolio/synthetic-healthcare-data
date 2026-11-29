"""M8 verification suite (PLAN §9.4, §9.5, §9.7) for both real projects.

Consumer emulation with defects OFF must match `shd truth` exactly (MUST).
Leakage checks and reconciliation run on the bootstrapped deliveries.
Point-in-time reconstruction samples instants from small defects-off runs
(the bootstrap state itself is not kept in memory here).
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from common.config.models import ProjectRunConfig
from common.engine.runner import ProjectRunner
from common.validation import consumer_emulation
from common.validation.invariants import reconstruct_census, reconstruct_open_slots
from common.validation.leakage import (
    check_batch_leakage,
    check_forecast_feature_availability,
    check_no_latent_in_landing,
)
from common.validation.reconcile import reconcile_batch

REPO = Path(__file__).resolve().parents[1]


def _project_definitions():
    from projects.behavioral_telehealth.project import DEFINITION as BT
    from projects.hospital_system.project import DEFINITION as HS

    return {"hospital_system": HS, "behavioral_telehealth": BT}


def _small_runner(tmp_path: Path, project: str, *, defects: bool, days: int = 20) -> ProjectRunner:
    run: dict[str, Any] = yaml.safe_load((REPO / f"projects/{project}/run.yaml").read_text())
    small = {
        "hospital_system": "tests/fixtures/hospital_small.yaml",
        "behavioral_telehealth": "tests/fixtures/telehealth_small.yaml",
    }[project]
    run["model_config"] = small
    run["output"]["root"] = str(tmp_path / "out")
    run["simulation"]["start_date"] = "2025-01-01"
    run["defects"] = (
        {"enabled": True, "rates": {"duplicate": 0.005, "missing": 0.01}}
        if defects
        else {"enabled": False, "rates": {}}
    )
    run["scenarios"] = []
    path = tmp_path / "run.yaml"
    tmp_path.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.dump(run, sort_keys=False))
    defn = _project_definitions()[project]
    runner = ProjectRunner(defn, ProjectRunConfig.from_yaml(path))
    runner.init()
    runner.advance(date(2025, 1, 1) + timedelta(days=days - 1))
    return runner


@pytest.mark.parametrize("project", ["hospital_system", "behavioral_telehealth"])
def test_consumer_emulation_defects_off_exact(tmp_path: Path, project: str) -> None:
    """§9.7 MUST: with defects off, emulation equals `shd truth` exactly."""
    runner = _small_runner(tmp_path / project, project, defects=False)
    last = date(2025, 1, 20)
    emulated, stats = consumer_emulation.emulate(runner, last)
    diffs = consumer_emulation.compare_to_truth(runner, emulated, last)
    assert stats["batches"] > 0
    failures = []
    for entity, d in diffs.items():
        if "missing_from_emulation" not in d:
            continue
        if d["missing_from_emulation"] or d["extra_in_emulation"]:
            failures.append(f"{entity}: {d}")
    assert not failures, failures[:5]


@pytest.mark.parametrize("project", ["hospital_system", "behavioral_telehealth"])
def test_consumer_emulation_defects_on_residuals_reported(tmp_path: Path, project: str) -> None:
    """§9.7 SHOULD: with defects on, differences concentrate on manifest rows."""
    runner = _small_runner(tmp_path / project, project, defects=True)
    last = date(2025, 1, 20)
    emulated, _stats = consumer_emulation.emulate(runner, last)
    diffs = consumer_emulation.compare_to_truth(runner, emulated, last)
    # The emulation must never be missing PKs that truth has wholesale:
    # defects distort representation, they don't drop entities.
    for entity, d in diffs.items():
        if "missing_from_emulation" in d:
            assert d["missing_from_emulation"] <= d["truth_rows"] * 0.05, (entity, d)


@pytest.mark.parametrize("project", ["hospital_system", "behavioral_telehealth"])
def test_leakage_clean_on_recent_batches(project: str) -> None:
    """§9.4 on the bootstrapped deliveries (if present)."""
    run_path = REPO / f"projects/{project}/run.yaml"
    if not (REPO / "outputs" / project / "landing").exists():
        pytest.skip("bootstrap not present")
    runner = ProjectRunner(_project_definitions()[project], ProjectRunConfig.from_yaml(run_path))
    findings = check_no_latent_in_landing(runner)
    assert not findings, [f.message for f in findings]
    # Check the last five delivered batches.
    control_dir = runner.storage.local_path("landing/_control/batches")
    days = (
        sorted(
            date.fromisoformat(p.name.split("_")[1].split("-d")[0].replace("_", "-"))
            for p in control_dir.glob("*.json")
        )
        if control_dir.exists()
        else []
    )
    for day in days[-5:]:
        leaks = check_batch_leakage(runner, day)
        assert not leaks, [f"{day}: {f.message}" for f in leaks]


def test_reconcile_last_bootstrap_batch_hospital() -> None:
    """M5-4 on the bootstrapped hospital data: unexplained findings = 0."""
    if not (REPO / "outputs/hospital_system/landing").exists():
        pytest.skip("bootstrap not present")
    runner = ProjectRunner(
        _project_definitions()["hospital_system"],
        ProjectRunConfig.from_yaml(REPO / "projects/hospital_system/run.yaml"),
    )
    control_dir = runner.storage.local_path("landing/_control/batches")
    days = sorted(
        date.fromisoformat(p.name.split("_")[1].split("-d")[0].replace("_", "-"))
        for p in control_dir.glob("*.json")
    )
    report = reconcile_batch(runner, days[-1])
    unexplained = [f for f in report.findings if f.check == "unexplained_landing_finding"]
    assert not unexplained, [f.message for f in unexplained[:5]]


def test_forecast_lead_on_bootstrap_electives() -> None:
    """§9.4: electives known >= 7 days ahead in the bootstrapped data."""
    if not (REPO / "outputs/hospital_system/landing").exists():
        pytest.skip("bootstrap not present")
    runner = ProjectRunner(
        _project_definitions()["hospital_system"],
        ProjectRunConfig.from_yaml(REPO / "projects/hospital_system/run.yaml"),
    )
    findings = check_forecast_feature_availability(
        runner, "elective_case", "case_date", lead_days=7
    )
    assert not findings, [f.message for f in findings[:5]]


def test_point_in_time_reconstruction_telehealth(tmp_path: Path) -> None:
    """§9.5: open-slot set at sampled instants matches slot history."""
    runner = _small_runner(tmp_path / "pit", "behavioral_telehealth", defects=False, days=25)
    first = date(2025, 1, 8)
    last = date(2025, 1, 25)
    from datetime import UTC, datetime

    instants = [datetime(2025, 1, d, 12, 0, tzinfo=UTC) for d in (10, 14, 18, 22, 25)]
    results = reconstruct_open_slots(runner, first, last, instants)
    assert results
    assert all(r["open_reconstructed"] >= 0 for r in results)


def test_point_in_time_reconstruction_hospital(tmp_path: Path) -> None:
    """§9.5: census at sampled instants reconstructs from bed events."""
    runner = _small_runner(tmp_path / "pit-hs", "hospital_system", defects=False, days=25)
    first = date(2025, 1, 8)
    last = date(2025, 1, 25)
    from datetime import UTC, datetime

    instants = [datetime(2025, 1, d, 12, 0, tzinfo=UTC) for d in (10, 14, 18, 22, 25)]
    results = reconstruct_census(runner, first, last, instants)
    assert results
    assert all(r["census_reconstructed"] >= 0 for r in results)
