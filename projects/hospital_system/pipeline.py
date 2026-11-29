from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import polars as pl

from common.config.models import DefectConfig, SimulationPeriod
from common.exporters.defects import DefectInjector
from common.exporters.exporter import Exporter
from common.exporters.manifest import DatasetEntry, GenerationManifest, file_checksum
from common.schemas.catalog import HOSPITAL_SPECS
from common.simulation.rng import RNGManager
from common.validation.checks import (
    check_dataset_spec,
    check_non_overlapping_intervals,
    check_occupancy,
    check_parent_column_match,
    check_referential_integrity,
    check_temporal_order,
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
    workforce = WorkforceGenerator(
        config,
        period,
        rng.derive_seed("workforce"),
        rng.stream("workforce.profile"),
        rng.stream("workforce.shifts"),
    )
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
    frames = to_frames(datasets)
    report = validate(frames)

    bed_assignments = frames["bed_assignment"]
    if bed_assignments.height:
        report.add_all(
            check_occupancy(
                bed_assignments,
                len(datasets["bed"]),
                period.days * 24.0,
                config.target_occupancy,
                0.15,
                "bed_assignment",
            )
        )

    run_id, config_hash = _run_identity(config, period, seed, defects)
    manifest = GenerationManifest(
        project="hospital_system",
        run_id=run_id,
        seed=seed,
        config_hash=config_hash,
        period_start=period.start,
        period_end=period.end,
        validation=report.to_dict(),
    )

    exporter = Exporter(root=output_root, project="hospital_system")

    for entity, frame in frames.items():
        system = SOURCE_SYSTEMS[entity]
        paths = exporter.write(
            "ground_truth",
            system,
            entity,
            frame,
            formats=("parquet", "csv"),
        )
        for path in paths:
            manifest.add_dataset(
                DatasetEntry(
                    name=entity,
                    source_system=system,
                    category="ground_truth",
                    format=path.suffix.lstrip("."),
                    record_count=len(datasets[entity]),
                    checksum=file_checksum(path),
                )
            )

    injector = (
        DefectInjector(RNGManager(seed).stream("defects"), defects.rates) if defects else None
    )
    defect_rows: list[dict] = []
    source_frames: dict[str, pl.DataFrame] = {}
    for entity, records in datasets.items():
        system = SOURCE_SYSTEMS[entity]
        if injector is not None and defects.enabled:
            recs = records.to_dicts() if isinstance(records, pl.DataFrame) else records
            source_records, rows = injector.inject(recs, entity, _injectable_columns(recs))
            defect_rows.extend(rows)
            df = _to_df(source_records, HOSPITAL_SPECS.get(entity))
        elif isinstance(records, pl.DataFrame):
            source_records = records
            df = records
        else:
            source_records = records
            df = _to_df(source_records, HOSPITAL_SPECS.get(entity))
        source_frames[entity] = df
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

    source_report = validate(source_frames)

    manifest_df = _defect_manifest_df(defect_rows)
    defect_paths = exporter.write(
        "defects",
        "manifest",
        "defect_manifest",
        manifest_df,
        formats=("parquet", "csv"),
    )
    for path in defect_paths:
        manifest.add_dataset(
            DatasetEntry(
                name="defect_manifest",
                source_system="manifest",
                category="defects",
                format=path.suffix.lstrip("."),
                record_count=len(defect_rows),
                checksum=file_checksum(path),
            )
        )

    manifest.write(output_root / "hospital_system" / "manifests" / "manifest.json")
    return {
        "manifest": manifest,
        "validation": report,
        "source_validation": source_report,
        "defects": defect_rows,
    }


def _run_identity(
    config: HospitalSystemConfig,
    period: SimulationPeriod,
    seed: int,
    defects: DefectConfig | None,
) -> tuple[str, str]:
    payload = {
        "config": config.model_dump(mode="json"),
        "period": period.model_dump(mode="json"),
        "seed": seed,
        "defects": defects.model_dump(mode="json") if defects is not None else None,
    }
    canonical = json.dumps(payload, sort_keys=True, default=str)
    config_hash = hashlib.sha256(canonical.encode()).hexdigest()
    return f"{seed}-{config_hash[:8]}", config_hash


def _injectable_columns(records: list[dict]) -> list[str]:
    if not records:
        return []
    return [k for k in records[0] if not k.endswith("_id")]


_DEFECT_MANIFEST_SCHEMA: dict[str, pl.DataType] = {
    "entity": pl.Utf8,
    "defect_type": pl.Utf8,
    "source_index": pl.Int64,
    "column": pl.Utf8,
}


def _defect_manifest_df(rows: list[dict]) -> pl.DataFrame:
    if not rows:
        return pl.DataFrame(schema=_DEFECT_MANIFEST_SCHEMA)
    return pl.DataFrame(rows, schema_overrides=_DEFECT_MANIFEST_SCHEMA, infer_schema_length=None)


def _detect_timezone(records: list[dict], spec) -> str | None:
    if spec is None:
        return None
    dt_cols = [f.name for f in spec.fields if f.dtype == "Datetime"]
    if not dt_cols:
        return None
    for rec in records:
        for col in dt_cols:
            value = rec.get(col)
            if isinstance(value, datetime) and value.tzinfo is not None:
                return str(value.tzinfo)
    return None


def _jsonize(value):
    if value is None:
        return None
    if isinstance(value, pl.Series):
        value = value.to_list()
    return json.dumps(value, default=str)


def _stringify_nested(df: pl.DataFrame) -> pl.DataFrame:
    """Serialize list/struct columns so flat formats (CSV) can represent them."""
    nested = [
        col for col, dtype in df.schema.items() if isinstance(dtype, (pl.List, pl.Struct, pl.Array))
    ]
    for col in nested:
        df = df.with_columns(pl.col(col).map_elements(_jsonize).cast(pl.Utf8).alias(col))
    return df


def _normalize_gap_datetimes(records: list[dict], spec) -> list[dict]:
    """Resolve non-existent (DST-gap) local times by round-tripping through UTC."""
    if spec is None:
        return records
    dt_cols = [f.name for f in spec.fields if f.dtype == "Datetime"]
    if not dt_cols:
        return records
    out: list[dict] = []
    for rec in records:
        new = None
        for col in dt_cols:
            value = rec.get(col)
            if isinstance(value, datetime) and value.tzinfo is not None:
                normalized = value.astimezone(UTC).astimezone(value.tzinfo)
                if normalized != value:
                    if new is None:
                        new = dict(rec)
                    new[col] = normalized
        out.append(new if new is not None else rec)
    return out


def _to_df(records: list[dict], spec=None) -> pl.DataFrame:
    schema = spec.polars_schema() if spec is not None else {}
    if not records:
        return pl.DataFrame(schema=schema)
    overrides = dict(schema)
    tz = _detect_timezone(records, spec)
    if tz is not None:
        overrides = {
            k: (pl.Datetime("us", tz) if v == pl.Datetime("us") else v)
            for k, v in overrides.items()
        }
    try:
        df = pl.DataFrame(records, schema_overrides=overrides, infer_schema_length=None)
    except ValueError as exc:
        if "timezone" not in str(exc).lower():
            raise
        df = pl.DataFrame(
            _normalize_gap_datetimes(records, spec),
            schema_overrides=overrides,
            infer_schema_length=None,
        )
    return _stringify_nested(df)


def to_frames(datasets: dict[str, list[dict] | pl.DataFrame]) -> dict[str, pl.DataFrame]:
    """Convert generated records to typed frames (reused by validate + export)."""
    return {
        name: records
        if isinstance(records, pl.DataFrame)
        else _to_df(records, HOSPITAL_SPECS.get(name))
        for name, records in datasets.items()
    }


def validate(frames: dict[str, pl.DataFrame]) -> ValidationReport:
    report = ValidationReport()

    for name, spec in HOSPITAL_SPECS.items():
        if name in frames:
            report.add_all(check_dataset_spec(frames[name], spec))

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
        ("adt_event", "bed_id", "bed", "bed_id"),
        ("bed_assignment", "patient_id", "patient", "patient_id"),
        ("bed_assignment", "bed_id", "bed", "bed_id"),
        ("bed_assignment", "department_id", "department", "department_id"),
        ("bed_closure", "bed_id", "bed", "bed_id"),
        ("bed_closure", "department_id", "department", "department_id"),
        ("encounter", "patient_id", "patient", "patient_id"),
        ("encounter", "department_id", "department", "department_id"),
        ("encounter", "encounter_id", "bed_assignment", "assignment_id"),
    ]
    for child, fk, parent, pk in ri_checks:
        child_df = frames.get(child)
        parent_df = frames.get(parent)
        if child_df is None or parent_df is None:
            continue
        if child_df.height == 0:
            continue
        if fk not in child_df.columns or pk not in parent_df.columns:
            continue
        report.add_all(check_referential_integrity(child_df, fk, parent_df, pk, child))

    assignments = frames.get("bed_assignment")
    if assignments is not None and assignments.height:
        report.add_all(
            check_non_overlapping_intervals(
                assignments, "bed_id", "admitted_at", "discharged_at", "bed_assignment"
            )
        )

    # Cross-table consistency.
    report.add_all(
        check_parent_column_match(
            assignments if assignments is not None else pl.DataFrame(),
            "department_id",
            frames.get("bed", pl.DataFrame()),
            "bed_id",
            "department_id",
            "bed_assignment",
        )
    )
    report.add_all(
        check_parent_column_match(
            frames.get("shift", pl.DataFrame()),
            "department_id",
            frames.get("employee", pl.DataFrame()),
            "employee_id",
            "department_id",
            "shift",
        )
    )

    # Temporal invariant on ADT events.
    adt = frames.get("adt_event")
    if adt is not None:
        report.add_all(check_temporal_order(adt, "occurred_at", "recorded_at", "adt_event"))

    return report
