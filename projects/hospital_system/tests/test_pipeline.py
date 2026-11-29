from __future__ import annotations

from common.simulation.rng import RNGManager
from projects.hospital_system.generators.finance import FinanceGenerator
from projects.hospital_system.generators.org import OrgGenerator
from projects.hospital_system.generators.workforce import WorkforceGenerator
from projects.hospital_system.pipeline import generate


def test_encounters_reference_patients_and_departments(config, period):
    datasets = generate(config, period, seed=1)
    encounters = datasets["encounter"]
    patient_ids = {p["patient_id"] for p in datasets["patient"]}
    department_ids = {d["department_id"] for d in datasets["department"]}
    assert encounters
    for e in encounters:
        assert e["patient_id"] in patient_ids
        assert e["department_id"] in department_ids
        assert e["diagnosis"] in config.diagnoses


def test_staffing_costs_reference_shifts_and_positive(config, period):
    datasets = generate(config, period, seed=1)
    costs = datasets["staffing_cost"]
    shift_ids = set(datasets["shift"]["shift_id"].to_list())
    assert costs.height > 0
    assert costs["shift_id"].is_in(shift_ids).all()
    assert (costs["hours"] > 0).all()
    assert (costs["cost"] > 0).all()


def test_pipeline_end_to_end(config, period, tmp_path):
    from common.config.models import DefectConfig
    from projects.hospital_system.pipeline import run_pipeline

    out = run_pipeline(config, period, seed=42, output_root=tmp_path)
    assert out["validation"].ok
    manifest = out["manifest"]
    assert manifest.datasets
    assert (tmp_path / "hospital_system" / "manifests" / "manifest.json").exists()

    out2 = run_pipeline(
        config,
        period,
        seed=42,
        output_root=tmp_path,
        defects=DefectConfig(enabled=True, rates={"duplicate": 0.05, "missing": 0.05}),
    )
    assert out2["defects"]
    assert (
        tmp_path / "hospital_system" / "ground_truth" / "org_system" / "facility.parquet"
    ).exists()
    assert (
        tmp_path / "hospital_system" / "defects" / "manifest" / "defect_manifest.parquet"
    ).exists()


def test_finance_deterministic(config, period):
    rng = RNGManager(1)
    org = OrgGenerator(rng.stream("org"), config)
    departments = org.departments()
    wf = WorkforceGenerator(
        config,
        period,
        rng.derive_seed("workforce"),
        rng.stream("workforce.profile"),
        rng.stream("workforce.shifts"),
    )
    employees = wf.employees(departments)
    shifts = wf.shifts(employees)
    fin1 = FinanceGenerator(RNGManager(1).stream("finance"), config)
    fin2 = FinanceGenerator(RNGManager(1).stream("finance"), config)
    assert fin1.staffing_costs(shifts, employees).equals(fin2.staffing_costs(shifts, employees))


def test_pipeline_deterministic(config, period):
    a = generate(config, period, seed=7)
    b = generate(config, period, seed=7)
    for key in a:
        if hasattr(a[key], "equals"):
            assert a[key].equals(b[key]), key
        else:
            assert a[key] == b[key], key


def test_incremental_matches_oneshot(config, period):
    from projects.hospital_system.pipeline import generate_incremental

    one = generate(config, period, seed=3)
    inc = generate_incremental(config, period, seed=3, batch_days=30)
    assert inc["adt_events"] == one["adt_event"]
    assert inc["bed_assignments"] == one["bed_assignment"]
    assert inc["bed_closures"] == one["bed_closure"]


def test_arrival_generation_resumes_from_checkpoint(config, period, tmp_path):
    """A batch's RNG state can be persisted and resumed in a fresh process."""
    from common.simulation.checkpoint import Checkpoint, load_checkpoint, save_checkpoint
    from projects.hospital_system.generators.patient import PatientGenerator
    from projects.hospital_system.simulation.adt import AdtSimulation

    seed = 5
    batch_days = 30

    # Process A: generate the first batch, then persist the RNG state.
    rng_a = RNGManager(seed)
    org = OrgGenerator(rng_a.stream("org"), config)
    departments = org.departments()
    patients = PatientGenerator(rng_a.stream("patient"), config, period, seed=seed).patients()
    adt_a = AdtSimulation(rng_a.stream("adt"), config, period)
    batch1, patient_index = adt_a.arrivals(departments, patients, 0, batch_days, 0)

    path = tmp_path / "checkpoint.pkl"
    save_checkpoint(
        path,
        Checkpoint(
            run_id="x",
            project="hospital_system",
            config_hash="x",
            event_count=0,
            period_start=period.start,
            period_end=period.end,
        ),
        rng_a.state(),
        {"patient_index": patient_index, "offset": batch_days},
    )

    # Process B: fresh RNGManager, restore state, continue remaining batches.
    data = load_checkpoint(path)
    rng_b = RNGManager(seed)
    rng_b.restore(data["rng"])
    adt_b = AdtSimulation(rng_b.stream("adt"), config, period)
    patient_index = data["state"]["patient_index"]
    offset = data["state"]["offset"]
    rest: list = []
    while offset < period.days:
        end = min(offset + batch_days, period.days)
        arrivals, patient_index = adt_b.arrivals(departments, patients, offset, end, patient_index)
        rest.extend(arrivals)
        offset = end

    # One-shot reference.
    rng_c = RNGManager(seed)
    adt_c = AdtSimulation(rng_c.stream("adt"), config, period)
    all_one_shot, _ = adt_c.arrivals(departments, patients, 0, period.days, 0)

    assert batch1 + rest == all_one_shot
