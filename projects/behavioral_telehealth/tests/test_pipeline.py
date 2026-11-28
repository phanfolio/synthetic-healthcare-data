from __future__ import annotations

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
