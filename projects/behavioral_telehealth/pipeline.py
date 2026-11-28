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
    provider_gen = ProviderGenerator(rng.stream("provider"), config, period, seed=seed)
    patient_gen = PatientGenerator(rng.stream("patient"), config, period, seed=seed)
    schedule_gen = ScheduleGenerator(rng.stream("schedule"), config, period)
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

    providers, licenses, network = _apply_provider_shortage(
        providers, licenses, network, config.scenarios, rng.stream("scenario")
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
    report = validate(datasets)

    run_id = f"run-{seed}"
    manifest = GenerationManifest(
        project="behavioral_telehealth",
        run_id=run_id,
        seed=seed,
        config_hash=hashlib.sha256(config.model_dump_json().encode()).hexdigest(),
        period_start=period.start,
        period_end=period.end,
        validation=report.to_dict(),
    )

    exporter = Exporter(root=output_root, project="behavioral_telehealth")

    # Clean ground truth is always written separately from the source exports.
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

    manifest.write(output_root / "behavioral_telehealth" / "manifests" / "manifest.json")
    return {"manifest": manifest, "validation": report, "defects": defect_rows}


def _injectable_columns(records: list[dict]) -> list[str]:
    if not records:
        return []
    return [k for k in records[0] if not k.endswith("_id")]


def _apply_provider_shortage(providers, licenses, network, scenarios, rng):
    """Remove a fraction of providers (and their licenses/network) per scenario."""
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
    )


def _to_df(records: list[dict]) -> pl.DataFrame:
    return pl.DataFrame() if not records else pl.DataFrame(records)


def validate(datasets: dict[str, list[dict]]) -> ValidationReport:
    report = ValidationReport()
    frames = {name: _to_df(records) for name, records in datasets.items()}

    ri_checks = [
        ("appointment", "patient_id", "patient", "patient_id"),
        ("appointment", "provider_id", "provider", "provider_id"),
        ("appointment", "slot_id", "appointment_slot", "slot_id"),
        ("appointment", "request_id", "scheduling_request", "request_id"),
        ("encounter", "appointment_id", "appointment", "appointment_id"),
        ("encounter", "provider_id", "provider", "provider_id"),
        ("assessment", "encounter_id", "encounter", "encounter_id"),
        ("patient_coverage", "patient_id", "patient", "patient_id"),
        ("patient_coverage", "plan_id", "plan", "plan_id"),
        ("network_participation", "provider_id", "provider", "provider_id"),
        ("network_participation", "plan_id", "plan", "plan_id"),
        ("state_license", "provider_id", "provider", "provider_id"),
        ("intake", "patient_id", "patient", "patient_id"),
        ("claim", "encounter_id", "encounter", "encounter_id"),
        ("claim", "patient_id", "patient", "patient_id"),
        ("claim", "provider_id", "provider", "provider_id"),
        ("claim_line", "claim_id", "claim", "claim_id"),
        ("claim_event", "claim_id", "claim", "claim_id"),
        ("payment", "claim_id", "claim", "claim_id"),
    ]
    for child, fk, parent, pk in ri_checks:
        child_df = frames.get(child)
        parent_df = frames.get(parent)
        if child_df is None or parent_df is None or child_df.height == 0 or parent_df.height == 0:
            continue
        report.add_all(check_referential_integrity(child_df, fk, parent_df, pk, child))

    slots = frames.get("appointment_slot")
    if slots is not None and slots.height:
        report.add_all(
            check_non_overlapping_intervals(
                slots, "provider_id", "slot_start", "slot_end", "appointment_slot"
            )
        )

    return report
