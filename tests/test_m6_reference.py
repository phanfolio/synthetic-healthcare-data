"""M6 acceptance tests: registry lint, assumption sidecars, Synthea fallback."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from common.config.assumptions import (
    invalid_entries,
    load_sidecar,
    missing_entries,
)
from common.reference.registry import lint_registry, load_registry

REPO = Path(__file__).resolve().parents[1]


def test_registry_lint_clean() -> None:
    sources = load_registry(REPO)
    assert sources, "registry is empty"
    problems = lint_registry(sources)
    assert not problems, problems


def test_registry_covers_spec_sources() -> None:
    sources = load_registry(REPO)
    required = {"synthea", "cms_synpuf", "nppes", "us_census_acs", "hcup", "bls_oes", "mimic_iv"}
    missing = required - set(sources)
    assert not missing, f"SPEC §4 sources missing from the registry: {missing}"


@pytest.mark.parametrize(
    ("config_path", "sidecar_path"),
    [
        (
            "projects/hospital_system/config/default.yaml",
            "projects/hospital_system/config/assumptions.yaml",
        ),
        (
            "projects/behavioral_telehealth/config/engine.yaml",
            "projects/behavioral_telehealth/config/assumptions.yaml",
        ),
    ],
)
def test_every_config_leaf_has_an_assumption(config_path: str, sidecar_path: str) -> None:
    config = yaml.safe_load((REPO / config_path).read_text())
    sidecar = load_sidecar(REPO / sidecar_path)
    missing = missing_entries(config, sidecar)
    assert not missing, f"undocumented config leaves: {missing[:8]}"
    assert not invalid_entries(sidecar)


def test_no_empirical_tag_without_provenance() -> None:
    for sidecar_path in (
        "projects/hospital_system/config/assumptions.yaml",
        "projects/behavioral_telehealth/config/assumptions.yaml",
    ):
        sidecar = load_sidecar(REPO / sidecar_path)
        for key, entry in sidecar.items():
            if entry.get("tag") in ("empirical", "derived"):
                assert entry.get("provenance"), f"{key}: {entry['tag']} without provenance"


# ---------------------------------------------------------------------------
# M6-4: Synthea integration (ADR-013) — fallback + tiny fixture


def test_synthea_fixture_parses() -> None:
    """The committed ~5-person Synthea-schema fixture parses back."""
    import csv

    fixture = REPO / "tests" / "fixtures" / "synthea" / "patients.csv"
    if not fixture.exists():
        pytest.skip("fixture not yet committed")
    with fixture.open() as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) >= 3


def test_synthea_fallback_generator() -> None:
    """Without a jar, the built-in simplified clinical generators run."""
    from common.generators.synthea import SyntheaRunner

    runner = SyntheaRunner(jar_path=None)
    assert runner.available is False
    frame = runner.fallback_history(seed=1, persons=5)
    assert frame is not None
