"""Shared fixtures for the engine test suite."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from common.config.models import ProjectRunConfig
from common.engine.runner import ProjectRunner

REPO = Path(__file__).resolve().parents[2]


def write_toy_run(
    tmp_path: Path,
    *,
    output_root: str | None = None,
    seed: int = 42,
    every_days: int = 1,
    retain_daily: int = 1000,
    defects_enabled: bool = True,
    start_date: str = "2025-01-01",
) -> Path:
    """Write a toy run.yaml into ``tmp_path`` and return its path."""
    run: dict[str, Any] = yaml.safe_load((REPO / "tests/engine_toy/run.yaml").read_text())
    run["seed"] = seed
    run["simulation"]["start_date"] = start_date
    run["checkpoint"] = {
        "every_days": every_days,
        "retain_daily": retain_daily,
        "retain_month_end": True,
    }
    run["defects"]["enabled"] = defects_enabled
    run["output"]["root"] = output_root or str(tmp_path / "out")
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "run.yaml"
    path.write_text(yaml.dump(run, sort_keys=False))
    return path


@pytest.fixture
def toy_runner(tmp_path: Path) -> ProjectRunner:
    path = write_toy_run(tmp_path, output_root=str(tmp_path / "out"))
    config = ProjectRunConfig.from_yaml(path)
    from tests.engine_toy.project import DEFINITION

    return ProjectRunner(DEFINITION, config)


@pytest.fixture
def through_45() -> date:
    return date(2025, 2, 14)  # start 2025-01-01 -> 45 simulated days
