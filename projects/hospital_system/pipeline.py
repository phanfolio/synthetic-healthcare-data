from __future__ import annotations

import hashlib
from pathlib import Path

import polars as pl

from common.config.models import DefectConfig, SimulationPeriod
from common.exporters.defects import DefectInjector
from common.exporters.exporter import Exporter
from common.exporters.manifest import DatasetEntry, GenerationManifest, file_checksum
from common.simulation.rng import RNGManager
from common.validation.checks import (
    check_non_overlapping_intervals,
    check_referential_integrity,
)
from common.validation.report import ValidationReport

from .config.models import HospitalSystemConfig
from .generators.clinical import ClinicalGenerator
from .generators.finance import FinanceGenerator
from .generators.org import OrgGenerator
from .generators.patient import PatientGenerator
from .generators.workforce import WorkforceGenerator
from .simulation.adt import AdtSimulation

SOURCE_SYSTEMS = {
    "facility": "org_system",
    "department": "org_system",
    "bed": "bed_management",
    "employee": "workforce_system",
    "shift": "workforce_system",
    "staffing_cost": "finance_system",
    "patient": "ehr_system",
    "adt_event": "adt_system",
    "bed_assignment": "bed_management",
    "bed_closure": "bed_management",
    "encounter": "ehr_system",
}


def generate(
    config: HospitalSystemConfig, period: SimulationPeriod, seed: int = 42
) -> dict[str, list[dict]]:
    rng = RNGManager(seed)

    org = OrgGenerator(rng.stream("org"), config)
    patient_gen = PatientGenerator(rng.stream("patient"), config, period, seed=seed)
    workforce = WorkforceGenerator(rng.stream("workforce"), config, period, seed=seed)
    clinical = ClinicalGenerator(rng.stream("clinical"), config)
    finance = FinanceGenerator(rng.stream("finance"), config)

    facilities = org.facilities()
    departments = org.departments()
    beds = org.beds(departments)
    patients = patient_gen.patients()
    employees = workforce.employees(departments)
    shifts = workforce.shifts(employees)

    adt = AdtSimulation(rng.stream("adt"), config, period)
    adt_result = adt.run(
        departments, beds, patients, config.scenarios, scenario_rng=rng.stream("scenario")
    )

    bed_assignments = adt_result["bed_assignments"]
    encounters = clinical.encounters(bed_assignments)
    staffing_costs = finance.staffing_costs(shifts, employees)

    return {
        "facility": facilities,
        "department": departments,
        "bed": beds,
        "employee": employees,
        "shift": shifts,
        "staffing_cost": staffing_costs,
        "patient": patients,
        "adt_event": adt_result["adt_events"],
        "bed_assignment": bed_assignments,
        "bed_closure": adt_result["bed_closures"],
        "encounter": encounters,
    }


def generate_incremental(
    config: HospitalSystemConfig,
    period: SimulationPeriod,
    seed: int = 42,
    batch_days: int = 30,
) -> dict:
    """Generate the ADT in time-ordered batches, resuming RNG state each batch.

    Static entities are generated once; temporal ADT arrivals are produced in
    windows of ``batch_days``, each resuming the arrival stream (and the patient
    index) where the previous batch left off. The resulting ADT events and bed
    assignments are identical to a one-shot historical run with the same seed.
    """
    rng = RNGManager(seed)

    org = OrgGenerator(rng.stream("org"), config)
    departments = org.departments()
    beds = org.beds(departments)
    patients = PatientGenerator(rng.stream("patient"), config, period, seed=seed).patients()

    adt = AdtSimulation(rng.stream("adt"), config, period)
    all_arrivals: list[tuple] = []
    patient_index = 0
    offset = 0
    while offset < period.days:
        end = min(offset + batch_days, period.days)
        arrivals, patient_index = adt.arrivals(departments, patients, offset, end, patient_index)
        all_arrivals.extend(arrivals)
        offset = end

    return adt.run(
        departments,
        beds,
        patients,
        config.scenarios,
        arrivals=all_arrivals,
        scenario_rng=rng.stream("scenario"),
    )


def run_pipeline(
    config: HospitalSystemConfig,
    period: SimulationPeriod,
    seed: int = 42,
    output_root: Path = Path("outputs"),
    defects: DefectConfig | None = None,
) -> dict:
    datasets = generate(config, period, seed)
    report = validate(datasets)

    run_id = f"run-{seed}"
    manifest = GenerationManifest(
        project="hospital_system",
        run_id=run_id,
        seed=seed,
        config_hash=hashlib.sha256(config.model_dump_json().encode()).hexdigest(),
        period_start=period.start,
        period_end=period.end,
        validation=report.to_dict(),
    )

    exporter = Exporter(root=output_root, project="hospital_system")

    for entity, records in datasets.items():
        exporter.write(
            "ground_truth",
            SOURCE_SYSTEMS[entity],
            entity,
            _to_df(records),
            formats=("parquet", "csv"),
        )

    injector = (
        DefectInjector(RNGManager(seed).stream("defects"), defects.rates) if defects else None
    )
    defect_rows: list[dict] = []
    for entity, records in datasets.items():
        system = SOURCE_SYSTEMS[entity]
        if injector is not None and defects.enabled:
            source_records, rows = injector.inject(records, entity, _injectable_columns(records))
            defect_rows.extend(rows)
        else:
            source_records = records
        df = _to_df(source_records)
        paths = exporter.write("source", system, entity, df, formats=("parquet", "csv"))
        for path in paths:
            manifest.add_dataset(
                DatasetEntry(
                    name=entity,
                    source_system=system,
                    category="source",
                    format=path.suffix.lstrip("."),
                    record_count=len(source_records),
                    checksum=file_checksum(path),
                )
            )

    if defect_rows:
        exporter.write(
            "defects",
            "manifest",
            "defect_manifest",
            _to_df(defect_rows),
            formats=("parquet", "csv"),
        )

    manifest.write(output_root / "hospital_system" / "manifests" / "manifest.json")
    return {"manifest": manifest, "validation": report, "defects": defect_rows}


def _injectable_columns(records: list[dict]) -> list[str]:
    if not records:
        return []
    return [k for k in records[0] if not k.endswith("_id")]


def _to_df(records: list[dict]) -> pl.DataFrame:
    return pl.DataFrame() if not records else pl.DataFrame(records)


def validate(datasets: dict[str, list[dict]]) -> ValidationReport:
    report = ValidationReport()
    frames = {name: _to_df(records) for name, records in datasets.items()}

    ri_checks = [
        ("department", "facility_id", "facility", "facility_id"),
        ("bed", "department_id", "department", "department_id"),
        ("employee", "department_id", "department", "department_id"),
        ("shift", "employee_id", "employee", "employee_id"),
        ("shift", "department_id", "department", "department_id"),
        ("staffing_cost", "shift_id", "shift", "shift_id"),
        ("staffing_cost", "employee_id", "employee", "employee_id"),
        ("staffing_cost", "department_id", "department", "department_id"),
        ("adt_event", "patient_id", "patient", "patient_id"),
        ("adt_event", "department_id", "department", "department_id"),
        ("bed_assignment", "patient_id", "patient", "patient_id"),
        ("bed_assignment", "bed_id", "bed", "bed_id"),
        ("bed_assignment", "department_id", "department", "department_id"),
        ("bed_closure", "bed_id", "bed", "bed_id"),
        ("bed_closure", "department_id", "department", "department_id"),
        ("encounter", "patient_id", "patient", "patient_id"),
        ("encounter", "department_id", "department", "department_id"),
    ]
    for child, fk, parent, pk in ri_checks:
        child_df = frames.get(child)
        parent_df = frames.get(parent)
        if child_df is None or parent_df is None or child_df.height == 0 or parent_df.height == 0:
            continue
        report.add_all(check_referential_integrity(child_df, fk, parent_df, pk, child))

    assignments = frames.get("bed_assignment")
    if assignments is not None and assignments.height:
        report.add_all(
            check_non_overlapping_intervals(
                assignments, "bed_id", "admitted_at", "discharged_at", "bed_assignment"
            )
        )

    return report
