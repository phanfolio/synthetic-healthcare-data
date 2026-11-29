from __future__ import annotations

from datetime import UTC, datetime

import polars as pl

from common.config.models import DefectConfig
from common.schemas.catalog import BEHAVIORAL_SPECS
from common.validation.checks import (
    check_dataset_spec,
    check_non_overlapping_intervals,
)
from projects.behavioral_telehealth.pipeline import run_pipeline, to_frames, validate


def test_pipeline_end_to_end(config, period, tmp_path):
    out = run_pipeline(config, period, seed=42, output_root=tmp_path)
    assert out["validation"].ok

    manifest = out["manifest"]
    assert manifest.datasets

    for entry in manifest.datasets:
        path = (
            tmp_path
            / "behavioral_telehealth"
            / entry.category
            / entry.source_system
            / f"{entry.name}.{entry.format}"
        )
        assert path.exists()

    assert (tmp_path / "behavioral_telehealth" / "manifests" / "manifest.json").exists()


def test_pipeline_reproducible(config, period, tmp_path):
    a = run_pipeline(config, period, seed=7, output_root=tmp_path / "a")
    b = run_pipeline(config, period, seed=7, output_root=tmp_path / "b")
    assert a["manifest"].config_hash == b["manifest"].config_hash
    checksums_a = {d.name: d.checksum for d in a["manifest"].datasets}
    checksums_b = {d.name: d.checksum for d in b["manifest"].datasets}
    assert checksums_a == checksums_b


def test_pipeline_with_defects(config, period, tmp_path):
    out = run_pipeline(
        config,
        period,
        seed=42,
        output_root=tmp_path,
        defects=DefectConfig(enabled=True, rates={"duplicate": 0.05, "missing": 0.05}),
    )
    assert out["defects"]
    assert (
        tmp_path / "behavioral_telehealth" / "ground_truth" / "intake_system" / "patient.parquet"
    ).exists()
    assert (
        tmp_path / "behavioral_telehealth" / "defects" / "manifest" / "defect_manifest.parquet"
    ).exists()


def test_larger_scale_smoke(config, period):
    from datetime import date

    from common.config.models import SimulationPeriod
    from projects.behavioral_telehealth.pipeline import generate

    bigger = config.model_copy(update={"num_providers": 40, "num_patients": 800})
    short = SimulationPeriod(start=date(2024, 1, 1), end=date(2024, 3, 31))
    datasets = generate(bigger, short, seed=1)
    assert len(datasets["patient"]) == 800
    assert validate(to_frames(datasets)).ok


def test_nested_interval_overlap_detected():
    # A=[0,10] contains B=[2,5] and C=[6,7]. C overlaps A but not B, so the
    # running-maximum logic must flag it even though B is the immediately
    # preceding interval.
    df = pl.DataFrame({"entity": ["e", "e", "e"], "start": [0, 2, 6], "end": [10, 5, 7]})
    findings = check_non_overlapping_intervals(df, "entity", "start", "end", "entity")
    assert len(findings) == 1
    assert "2 overlapping interval" in findings[0].message


def test_empty_parent_is_orphan_error():
    # A non-empty child with an empty parent is an orphan error, not a skip.
    datasets = {
        "patient": [],
        "appointment": [
            {
                "appointment_id": "APP_0",
                "request_id": "REQ_0",
                "patient_id": "PAT_0",
                "provider_id": "PROV_0",
                "slot_id": "SLOT_0",
                "scheduled_start": datetime(2024, 1, 1, tzinfo=UTC),
                "scheduled_end": datetime(2024, 1, 1, 0, 30, tzinfo=UTC),
                "status": "completed",
            }
        ],
    }
    report = validate(to_frames(datasets))
    assert any(f.check == "referential_integrity" and f.level == "error" for f in report.findings)


def test_dataset_spec_duplicate_primary_key():
    df = pl.DataFrame({"payer_id": ["PAYER_000", "PAYER_000"], "name": ["Aetna", "Aetna"]})
    findings = check_dataset_spec(df, BEHAVIORAL_SPECS["payer"])
    assert any(f.check == "primary_key_unique" for f in findings)
