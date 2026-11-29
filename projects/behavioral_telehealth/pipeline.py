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
from common.schemas.catalog import BEHAVIORAL_SPECS
from common.simulation.rng import RNGManager
from common.validation.checks import (
    Finding,
    check_dataset_spec,
    check_non_overlapping_intervals,
    check_referential_integrity,
)
from common.validation.report import ValidationReport

from .config.models import BehavioralTelehealthConfig
from .generators.clinical import ClinicalGenerator
from .generators.insurance import InsuranceGenerator
from .generators.patient import PatientGenerator
from .generators.provider import ProviderGenerator
from .generators.schedule import ScheduleGenerator
from .simulation.claims import ClaimsSimulation
from .simulation.scheduling import SchedulingSimulation

SOURCE_SYSTEMS = {
    "payer": "insurance_system",
    "plan": "insurance_system",
    "provider": "credentialing_system",
    "state_license": "credentialing_system",
    "network_participation": "credentialing_system",
    "patient": "intake_system",
    "patient_coverage": "insurance_system",
    "intake": "intake_system",
    "provider_schedule": "scheduling_system",
    "time_off": "scheduling_system",
    "appointment_slot": "scheduling_system",
    "scheduling_request": "scheduling_system",
    "appointment": "scheduling_system",
    "appointment_status_history": "scheduling_system",
    "encounter": "ehr_system",
    "assessment": "ehr_system",
    "claim": "revenue_system",
    "claim_line": "revenue_system",
    "claim_event": "revenue_system",
    "payment": "revenue_system",
}


def generate(
    config: BehavioralTelehealthConfig, period: SimulationPeriod, seed: int = 42
) -> dict[str, list[dict]]:
    """Run all generators and simulations, returning entity -> records."""

    rng = RNGManager(seed)

    insurance = InsuranceGenerator(rng.stream("insurance"), config)
    provider_gen = ProviderGenerator(
        config,
        period,
        rng.derive_seed("provider"),
        rng.stream("provider.profile"),
        rng.stream("provider.license"),
        rng.stream("provider.network"),
    )
    patient_gen = PatientGenerator(
        config,
        period,
        rng.derive_seed("patient"),
        rng.stream("patient.profile"),
        rng.stream("patient.coverage"),
        rng.stream("patient.intake"),
    )
    schedule_gen = ScheduleGenerator(
        config, period, rng.stream("schedule.template"), rng.stream("schedule.time_off")
    )
    clinical = ClinicalGenerator(rng.stream("clinical"), config)
    claims_sim = ClaimsSimulation(rng.stream("claims"), config, period)

    payers = insurance.payers()
    plans = insurance.plans()
    providers = provider_gen.providers()
    licenses = provider_gen.licenses()
    network = provider_gen.network_participation(plans)
    patients = patient_gen.patients()
    coverage = patient_gen.coverage(plans)
    intakes = patient_gen.intakes()
    schedules = schedule_gen.schedules()
    time_off = schedule_gen.time_off()
    slots = schedule_gen.slots(schedules, time_off)

    providers, licenses, network, schedules, time_off, slots = _apply_provider_shortage(
        providers,
        licenses,
        network,
        schedules,
        time_off,
        slots,
        config.scenarios,
        rng.stream("scenario"),
    )

    scheduling = SchedulingSimulation(rng.stream("scheduling"), config, period)
    result = scheduling.run(intakes, patients, coverage, licenses, network, slots)

    encounters = clinical.encounters(result["appointments"], result["scheduling_requests"], intakes)
    assessments = clinical.assessments(encounters)
    claims = claims_sim.run(encounters, coverage)

    return {
        "payer": payers,
        "plan": plans,
        "provider": providers,
        "state_license": licenses,
        "network_participation": network,
        "patient": patients,
        "patient_coverage": coverage,
        "intake": intakes,
        "provider_schedule": schedules,
        "time_off": time_off,
        "appointment_slot": result["slots"],
        "scheduling_request": result["scheduling_requests"],
        "appointment": result["appointments"],
        "appointment_status_history": result["appointment_status_history"],
        "encounter": encounters,
        "assessment": assessments,
        "claim": claims["claims"],
        "claim_line": claims["claim_lines"],
        "claim_event": claims["claim_events"],
        "payment": claims["payments"],
    }


def run_pipeline(
    config: BehavioralTelehealthConfig,
    period: SimulationPeriod,
    seed: int = 42,
    output_root: Path = Path("outputs"),
    defects: DefectConfig | None = None,
) -> dict:
    """Run generation, validate, and export ground truth + (defective) source."""

    datasets = generate(config, period, seed)
    frames = to_frames(datasets)
    report = validate(frames)

    run_id, config_hash = _run_identity(config, period, seed, defects)
    manifest = GenerationManifest(
        project="behavioral_telehealth",
        run_id=run_id,
        seed=seed,
        config_hash=config_hash,
        period_start=period.start,
        period_end=period.end,
        validation=report.to_dict(),
    )

    exporter = Exporter(root=output_root, project="behavioral_telehealth")

    # Clean ground truth is always written separately from the source exports.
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
            source_records, rows = injector.inject(records, entity, _injectable_columns(records))
            defect_rows.extend(rows)
        else:
            source_records = records
        df = _to_df(source_records, BEHAVIORAL_SPECS.get(entity))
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

    # Validate the (possibly defective) source separately so injected defects are
    # distinguishable from generation bugs.
    source_report = validate(source_frames)

    # Always write the defect manifest (empty runs keep the schema on disk).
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

    manifest.write(output_root / "behavioral_telehealth" / "manifests" / "manifest.json")
    return {
        "manifest": manifest,
        "validation": report,
        "source_validation": source_report,
        "defects": defect_rows,
    }


def _run_identity(
    config: BehavioralTelehealthConfig,
    period: SimulationPeriod,
    seed: int,
    defects: DefectConfig | None,
) -> tuple[str, str]:
    """Canonical run identity: hash config + period + seed + defect rates."""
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


def _apply_provider_shortage(
    providers, licenses, network, schedules, time_off, slots, scenarios, rng
):
    """Remove a fraction of providers (and every row referencing them) per scenario.

    Filters licenses, network participation, schedules, time-off, and slots so no
    orphaned rows point at a removed provider.
    """
    active = {p["provider_id"] for p in providers}
    for sc in scenarios:
        if sc.kind != "provider_shortage":
            continue
        n_remove = round(len(providers) * sc.magnitude)
        removed = set(rng.choice(sorted(active), size=min(n_remove, len(active)), replace=False))
        active -= removed
    return (
        [p for p in providers if p["provider_id"] in active],
        [l for l in licenses if l["provider_id"] in active],
        [n for n in network if n["provider_id"] in active],
        [s for s in schedules if s["provider_id"] in active],
        [t for t in time_off if t["provider_id"] in active],
        [s for s in slots if s["provider_id"] in active],
    )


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
    """Resolve non-existent (DST-gap) local times by round-tripping through UTC.

    Wall-clock arithmetic in a generator can produce a tz-aware datetime whose
    local time does not exist (e.g. 02:14 during the spring-forward gap). Polars
    rejects such values, so this normalizes them to the post-transition local
    time (a no-op for already-valid datetimes).
    """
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
    """Build a typed frame from an explicit schema, tolerating unknown columns."""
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


def to_frames(datasets: dict[str, list[dict]]) -> dict[str, pl.DataFrame]:
    """Convert generated records to typed frames (reused by validate + export)."""
    return {
        name: _to_df(records, BEHAVIORAL_SPECS.get(name)) for name, records in datasets.items()
    }


def validate(frames: dict[str, pl.DataFrame]) -> ValidationReport:
    report = ValidationReport()

    # Structural checks driven by the DatasetSpec catalog (PK, required, dtype).
    for name, spec in BEHAVIORAL_SPECS.items():
        if name in frames:
            report.add_all(check_dataset_spec(frames[name], spec))

    ri_checks = [
        ("appointment", "patient_id", "patient", "patient_id"),
        ("appointment", "provider_id", "provider", "provider_id"),
        ("appointment", "slot_id", "appointment_slot", "slot_id"),
        ("appointment", "request_id", "scheduling_request", "request_id"),
        ("encounter", "appointment_id", "appointment", "appointment_id"),
        ("encounter", "provider_id", "provider", "provider_id"),
        ("encounter", "patient_id", "patient", "patient_id"),
        ("assessment", "encounter_id", "encounter", "encounter_id"),
        ("assessment", "patient_id", "patient", "patient_id"),
        ("patient_coverage", "patient_id", "patient", "patient_id"),
        ("patient_coverage", "plan_id", "plan", "plan_id"),
        ("network_participation", "provider_id", "provider", "provider_id"),
        ("network_participation", "plan_id", "plan", "plan_id"),
        ("state_license", "provider_id", "provider", "provider_id"),
        ("intake", "patient_id", "patient", "patient_id"),
        ("provider_schedule", "provider_id", "provider", "provider_id"),
        ("time_off", "provider_id", "provider", "provider_id"),
        ("appointment_slot", "provider_id", "provider", "provider_id"),
        ("appointment_status_history", "appointment_id", "appointment", "appointment_id"),
        ("scheduling_request", "patient_id", "patient", "patient_id"),
        ("scheduling_request", "intake_id", "intake", "intake_id"),
        ("scheduling_request", "plan_id", "plan", "plan_id"),
        ("scheduling_request", "provider_id", "provider", "provider_id"),
        ("claim", "encounter_id", "encounter", "encounter_id"),
        ("claim", "patient_id", "patient", "patient_id"),
        ("claim", "provider_id", "provider", "provider_id"),
        ("claim", "plan_id", "plan", "plan_id"),
        ("plan", "payer_id", "payer", "payer_id"),
        ("claim_line", "claim_id", "claim", "claim_id"),
        ("claim_event", "claim_id", "claim", "claim_id"),
        ("payment", "claim_id", "claim", "claim_id"),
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

    slots = frames.get("appointment_slot")
    if slots is not None and slots.height:
        report.add_all(
            check_non_overlapping_intervals(
                slots, "provider_id", "slot_start", "slot_end", "appointment_slot"
            )
        )

    # Business-rule invariants.
    report.add_all(_check_status_history_order(frames))
    report.add_all(_check_license_at_appointment(frames))
    report.add_all(_check_claim_payments(frames))

    return report


def _check_status_history_order(frames: dict[str, pl.DataFrame]) -> list[Finding]:
    df = frames.get("appointment_status_history")
    if df is None or df.height == 0:
        return []
    if not {"appointment_id", "status", "at"} <= set(df.columns):
        return []
    scheduled = (
        df.filter(pl.col("status") == "scheduled")
        .group_by("appointment_id")
        .agg(pl.col("at").min().alias("scheduled_at"))
    )
    final = (
        df.filter(pl.col("status") != "scheduled")
        .group_by("appointment_id")
        .agg(pl.col("at").max().alias("final_at"))
    )
    bad = scheduled.join(final, on="appointment_id", how="inner").filter(
        pl.col("scheduled_at") > pl.col("final_at")
    )
    if bad.height:
        return [
            Finding(
                level="error",
                check="status_history_order",
                entity="appointment_status_history",
                message=(
                    f"{bad.height} appointment(s) have a final status timestamp "
                    f"earlier than their scheduled timestamp"
                ),
            )
        ]
    return []


def _check_license_at_appointment(frames: dict[str, pl.DataFrame]) -> list[Finding]:
    appts = frames.get("appointment")
    patients = frames.get("patient")
    licenses = frames.get("state_license")
    if appts is None or patients is None or licenses is None:
        return []
    if appts.height == 0 or patients.height == 0 or licenses.height == 0:
        return []
    if not {"appointment_id", "patient_id", "provider_id", "scheduled_start"} <= set(appts.columns):
        return []
    if not {"patient_id", "state"} <= set(patients.columns):
        return []
    if not {"provider_id", "state", "effective_date", "expiration_date"} <= set(licenses.columns):
        return []
    appt = appts.join(
        patients.select(["patient_id", "state"]), on="patient_id", how="left"
    ).with_columns(appt_date=pl.col("scheduled_start").dt.date())
    joined = appt.join(
        licenses.select(["provider_id", "state", "effective_date", "expiration_date"]),
        on=["provider_id", "state"],
        how="left",
    )
    valid = joined.filter(
        (pl.col("effective_date") <= pl.col("appt_date"))
        & (pl.col("appt_date") <= pl.col("expiration_date"))
    )
    valid_ids = set(valid["appointment_id"].to_list())
    missing = sorted(set(appt["appointment_id"].to_list()) - valid_ids)
    if missing:
        return [
            Finding(
                level="error",
                check="license_at_appointment",
                entity="appointment",
                message=(
                    f"{len(missing)} appointment(s) have no valid in-state license on the "
                    f"appointment date; examples: {missing[:5]}"
                ),
            )
        ]
    return []


def _check_claim_payments(frames: dict[str, pl.DataFrame]) -> list[Finding]:
    findings: list[Finding] = []
    payments = frames.get("payment")
    claims = frames.get("claim")
    if payments is None or claims is None or payments.height == 0 or claims.height == 0:
        return findings
    if not {"payment_id", "claim_id", "amount", "paid_at"} <= set(payments.columns):
        return findings
    if not {"claim_id", "total_charge", "submitted_date"} <= set(claims.columns):
        return findings
    joined = payments.join(
        claims.select(["claim_id", "total_charge", "submitted_date"]),
        on="claim_id",
        how="inner",
    )
    over = joined.filter(pl.col("amount") > pl.col("total_charge"))
    if over.height:
        findings.append(
            Finding(
                level="error",
                check="payment_amount",
                entity="payment",
                message=f"{over.height} payment(s) exceed the claim total_charge",
            )
        )
    early = joined.filter(pl.col("paid_at") < pl.col("submitted_date"))
    if early.height:
        findings.append(
            Finding(
                level="error",
                check="payment_order",
                entity="payment",
                message=f"{early.height} payment(s) occur before their claim's submission",
            )
        )
    return findings
