from __future__ import annotations

import hashlib
from pathlib import Path

import polars as pl

from common.config.models import SimulationPeriod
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
from .simulation.scheduling import SchedulingSimulation


def run_pipeline(
    config: BehavioralTelehealthConfig,
    period: SimulationPeriod,
    seed: int = 42,
    output_root: Path = Path("outputs"),
) -> dict:
    """Run the full behavioral-telehealth generation, export, and validation."""

    rng = RNGManager(seed)

    insurance = InsuranceGenerator(rng.stream("insurance"), config)
    provider_gen = ProviderGenerator(rng.stream("provider"), config, period, seed=seed)
    patient_gen = PatientGenerator(rng.stream("patient"), config, period, seed=seed)
    schedule_gen = ScheduleGenerator(rng.stream("schedule"), config, period)
    clinical = ClinicalGenerator(rng.stream("clinical"), config)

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

    sim = SchedulingSimulation(rng.stream("scheduling"), config, period)
    result = sim.run(intakes, patients, coverage, licenses, network, slots)

    encounters = clinical.encounters(result["appointments"], result["scheduling_requests"], intakes)
    assessments = clinical.assessments(encounters)

    datasets: dict[str, tuple[str, list[dict]]] = {
        "payer": ("insurance_system", payers),
        "plan": ("insurance_system", plans),
        "provider": ("credentialing_system", providers),
        "state_license": ("credentialing_system", licenses),
        "network_participation": ("credentialing_system", network),
        "patient": ("intake_system", patients),
        "patient_coverage": ("insurance_system", coverage),
        "intake": ("intake_system", intakes),
        "provider_schedule": ("scheduling_system", schedules),
        "time_off": ("scheduling_system", time_off),
        "appointment_slot": ("scheduling_system", result["slots"]),
        "scheduling_request": ("scheduling_system", result["scheduling_requests"]),
        "appointment": ("scheduling_system", result["appointments"]),
        "appointment_status_history": (
            "scheduling_system",
            result["appointment_status_history"],
        ),
        "encounter": ("ehr_system", encounters),
        "assessment": ("ehr_system", assessments),
    }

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
    for entity, (system, records) in datasets.items():
        df = _to_df(records)
        paths = exporter.write("source", system, entity, df, formats=("parquet", "csv"))
        for path in paths:
            manifest.add_dataset(
                DatasetEntry(
                    name=entity,
                    source_system=system,
                    category="source",
                    format=path.suffix.lstrip("."),
                    record_count=len(records),
                    checksum=file_checksum(path),
                )
            )

    manifest.write(output_root / "behavioral_telehealth" / "manifests" / "manifest.json")
    return {"manifest": manifest, "validation": report}


def _to_df(records: list[dict]) -> pl.DataFrame:
    return pl.DataFrame() if not records else pl.DataFrame(records)


def validate(datasets: dict[str, tuple[str, list[dict]]]) -> ValidationReport:
    report = ValidationReport()
    frames = {name: _to_df(records) for name, (_, records) in datasets.items()}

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
