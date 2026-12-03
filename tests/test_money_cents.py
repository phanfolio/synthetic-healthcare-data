"""Integer-cent money columns: helper behaviour and additive emission.

Money is emitted as legacy Float64 dollars plus an exact Int64 ``<col>_cents``
sibling. Cents are derived from component cents where a total is defined as a
sum/difference, so cents reconcile exactly (and may differ from
``to_cents(float_total)`` by a cent).
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import yaml

from common.config.models import ProjectRunConfig
from common.engine import truth as truth_mod
from common.engine.runner import ProjectRunner
from common.utilities.money import cents_expr, to_cents
from projects.registry import PROJECTS

REPO = Path(__file__).resolve().parents[1]

VALUES = [0.125, 2.675, 1.005, 0.0, None, -2.675, -0.125, 1234567.891, 0.285, 99.995, 12.34]


def test_to_cents_half_up_on_shortest_repr() -> None:
    assert to_cents(None) is None
    assert to_cents(0.0) == 0
    assert to_cents(0.125) == 13
    assert to_cents(2.675) == 268  # binary value is 2.67499..; repr is 2.675
    assert to_cents(1.005) == 101
    assert to_cents(-2.675) == -268
    assert to_cents(12.34) == 1234
    assert isinstance(to_cents(5), int)


def test_cents_expr_matches_to_cents() -> None:
    frame = pl.DataFrame({"a": VALUES}, schema={"a": pl.Float64})
    got = frame.select(c=cents_expr("a"))["c"]
    assert got.dtype == pl.Int64
    assert got.to_list() == [to_cents(v) for v in VALUES]


# ---------------------------------------------------------------------------
# Small-fixture runs

# entity -> money columns that must carry a populated `_cents` sibling.
HOSPITAL_MONEY = {
    "staffing_cost": ["cost"],
    "encounter_charge": ["unit_charge", "total_charge"],
    "department_budget": ["labor_budget", "supplies_budget"],
}
TELEHEALTH_MONEY = {
    "fee_schedule": ["allowed_amount"],
    "eligibility_response": ["copay", "deductible_remaining"],
    "claim_event": ["amount"],
    "remittance": ["total_amount"],
    "remittance_line": ["paid_amount", "adjustment_amount", "patient_responsibility"],
    "write_off": ["amount"],
}


def _small_runner(tmp_path: Path, project: str, days: int) -> tuple[ProjectRunner, date]:
    run: dict[str, Any] = yaml.safe_load((REPO / f"projects/{project}/run.yaml").read_text())
    run["model_config"] = PROJECTS[project].small_fixture
    run["output"]["root"] = str(tmp_path / "out")
    run["simulation"]["start_date"] = "2025-01-01"
    run["defects"] = {"enabled": False, "rates": {}}
    run["scenarios"] = []
    path = tmp_path / "run.yaml"
    tmp_path.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.dump(run, sort_keys=False))
    defn = PROJECTS[project].definition()
    runner = ProjectRunner(defn, ProjectRunConfig.from_yaml(path))
    runner.init()
    last = date(2025, 1, 1) + timedelta(days=days - 1)
    runner.advance(last)
    return runner, last


# Entities too slow to appear in a short run: only the schema is checked.
SCHEMA_ONLY = {"write_off"}


def _check_columns(
    runner: ProjectRunner, last: date, money: dict[str, list[str]]
) -> dict[str, pl.DataFrame]:
    frames: dict[str, pl.DataFrame] = {}
    for entity, columns in money.items():
        frame = truth_mod.materialize(runner, last, entity)
        frames[entity] = frame
        schema_only = entity in SCHEMA_ONLY
        assert schema_only or frame.height > 0, entity
        for col in columns:
            cents = f"{col}_cents"
            assert cents in frame.columns, (entity, cents)
            assert frame.schema[cents] == pl.Int64, (entity, cents)
            if schema_only:
                continue
            # populated exactly where the float is populated
            assert frame[col].is_null().to_list() == frame[cents].is_null().to_list(), (
                entity,
                col,
            )
            both = frame.filter(pl.col(col).is_not_null())
            assert both.height > 0, (entity, col)
            diff = (both[cents] - both[col] * 100).abs().max()
            assert diff is not None and diff <= 1.0, (entity, col, diff)
    return frames


def test_hospital_cents_columns(tmp_path: Path) -> None:
    runner, last = _small_runner(tmp_path / "h", "hospital_system", 20)
    frames = _check_columns(runner, last, HOSPITAL_MONEY)
    charge = frames["encounter_charge"]
    assert (charge["total_charge_cents"] == charge["quantity"] * charge["unit_charge_cents"]).all()


def test_telehealth_cents_columns_and_reconciliation(tmp_path: Path) -> None:
    runner, last = _small_runner(tmp_path / "t", "behavioral_telehealth", 60)
    frames = _check_columns(runner, last, TELEHEALTH_MONEY)

    lines = frames["remittance_line"]
    rem = frames["remittance"]
    sums = lines.group_by("remittance_id").agg(pl.col("paid_amount_cents").sum().alias("s"))
    joined = rem.join(sums, on="remittance_id", how="inner")
    assert joined.height == rem.height
    assert (joined["total_amount_cents"] == joined["s"]).all()
