from __future__ import annotations

from common.config.models import DefectConfig
from projects.behavioral_telehealth.pipeline import run_pipeline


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
    from projects.behavioral_telehealth.pipeline import generate, validate

    bigger = config.model_copy(update={"num_providers": 40, "num_patients": 800})
    short = SimulationPeriod(start=date(2024, 1, 1), end=date(2024, 3, 31))
    datasets = generate(bigger, short, seed=1)
    assert len(datasets["patient"]) == 800
    assert validate(datasets).ok
