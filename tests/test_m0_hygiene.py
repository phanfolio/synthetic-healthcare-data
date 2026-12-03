"""M0 hygiene acceptance tests (PLAN §8, M0-3 … M0-5)."""

from __future__ import annotations

import polars as pl
import pytest
from pydantic import ValidationError

from common.config.models import ProjectRunConfig
from common.exporters.frames import DEFECT_MANIFEST_SCHEMA, defect_manifest_df
from projects.behavioral_telehealth.config.models import TelehealthScenarioConfig
from projects.hospital_system.config.models import (
    HospitalScenarioConfig,
    HospitalScenarioKind,
)
from projects.hospital_system.project import build_engine as hs_build_engine


def test_defect_manifest_schema_identical_empty_and_populated() -> None:
    """M0-4 / CO-2: empty and non-empty manifests have the same columns/types."""
    empty = defect_manifest_df([])
    populated = defect_manifest_df(
        [
            {
                "defect_id": "000001",
                "entity": "patient",
                "defect_type": "duplicate",
                "row_key": 3,
                "column": None,
                "original_value": None,
                "injected_value": None,
                "details": '{"duplicate_of": 1}',
            }
        ]
    )
    assert empty.schema == populated.schema
    assert dict(empty.schema) == DEFECT_MANIFEST_SCHEMA
    # All value columns are Utf8, so a null-only value column stays Utf8.
    assert populated.schema["original_value"] == pl.Utf8


def test_hospital_unknown_scenario_kind_raises() -> None:
    """M0-5 / CO-3: an unknown hospital scenario kind fails validation."""
    with pytest.raises(ValidationError):
        HospitalScenarioConfig(name="typo", kind="staffing_reduktion", magnitude=0.5)


def test_telehealth_unknown_scenario_kind_raises() -> None:
    """M0-5 / CO-3: an unknown telehealth scenario kind fails validation."""
    with pytest.raises(ValidationError):
        TelehealthScenarioConfig(name="typo", kind="provider_shortagee", magnitude=0.5)


def test_known_scenario_kinds_accepted() -> None:
    assert HospitalScenarioConfig(name="s", kind="staffing_reduction", magnitude=0.5)
    assert TelehealthScenarioConfig(name="s", kind="provider_shortage", magnitude=0.5)


def test_project_configs_reject_unknown_scenario_kinds() -> None:
    """The hospital engine refuses unknown scenario kinds at build time (CO-3)."""
    run = ProjectRunConfig.model_validate(
        {
            "project": "hospital_system",
            "seed": 42,
            "model_config": "projects/hospital_system/config/default.yaml",
            "simulation": {"start_date": "2024-12-01", "home_timezone": "America/Chicago"},
            "scenarios": [
                {"name": "s", "kind": "no_such_kind", "magnitude": 0.5, "start": "2025-01-06"}
            ],
        }
    )
    with pytest.raises(ValueError, match="no_such_kind"):
        hs_build_engine(run)


def test_hospital_engine_accepts_known_scenario_kinds() -> None:
    run = ProjectRunConfig.model_validate(
        {
            "project": "hospital_system",
            "seed": 42,
            "model_config": "projects/hospital_system/config/default.yaml",
            "simulation": {"start_date": "2024-12-01", "home_timezone": "America/Chicago"},
            "scenarios": [
                {"name": "s", "kind": "seasonal_surge", "magnitude": 0.15, "start": "2025-01-06"}
            ],
        }
    )
    engine = hs_build_engine(run)
    assert engine is not None
    assert HospitalScenarioKind("seasonal_surge") == "seasonal_surge"
