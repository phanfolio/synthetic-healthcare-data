"""Regression tests for hospital generator bugs found by clean-truth validation."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl
import pytest

from common.engine.runner import ProjectRunner
from tests.hospital.test_hospital_flows import gt_all
from tests.test_m8_verification import _small_runner

FIRST = date(2024, 12, 31)
LAST = date(2025, 1, 20)


@pytest.fixture(scope="module")
def runner(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    path: Path = tmp_path_factory.mktemp("hospital_bugs")
    return _small_runner(path, "hospital_system", defects=False)


@pytest.mark.parametrize(
    ("entity", "pk"),
    [("bed_request", "bed_request_id"), ("discharge_plan", "discharge_plan_id")],
)
def test_entity_versions_are_distinguishable(runner: ProjectRunner, entity: str, pk: str) -> None:
    df = gt_all(runner, entity, FIRST, LAST)
    # Versions of one key never share source_updated_at.
    assert df.select(pl.struct(pk, "source_updated_at").is_duplicated().any()).item() is False
    # source_created_at is the original creation instant on every version.
    assert (
        df.group_by(pk)
        .agg(pl.col("source_created_at").n_unique())
        .get_column("source_created_at")
        .max()
        == 1
    )
    assert (df["source_updated_at"] >= df["source_created_at"]).all()


def test_bed_assignment_close_keeps_patient_and_department(runner: ProjectRunner) -> None:
    df = gt_all(runner, "bed_assignment", FIRST, LAST)
    assert df["patient_id"].null_count() == 0
    assert (df["patient_id"] != "").all()
    assert (df["department_id"] != "").all()


def test_discharge_disposition_null_until_discharge(runner: ProjectRunner) -> None:
    df = gt_all(runner, "encounter", FIRST, LAST)
    assert (df["discharge_disposition"] != "").all()
    open_rows = df.filter(pl.col("occurred_to").is_null())
    assert open_rows["discharge_disposition"].null_count() == open_rows.height


def test_cleaning_evs_employees_exist(runner: ProjectRunner) -> None:
    cleaning = gt_all(runner, "cleaning_request", FIRST, LAST)
    employees = set(gt_all(runner, "employee", FIRST, LAST)["employee_id"])
    used = set(cleaning["evs_employee_id"].drop_nulls())
    assert used
    assert used <= employees
