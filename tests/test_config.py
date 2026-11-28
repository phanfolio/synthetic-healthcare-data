from __future__ import annotations

from pathlib import Path

import pytest

from common.config.loader import ConfigError, config_hash, load_run_config
from common.config.models import SimulationPeriod


def _write_config(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "run.yaml"
    p.write_text(body)
    return p


VALID = """
run_id: smoke
project: behavioral_telehealth
seed:
  master: 7
simulation_period:
  start: 2024-01-01
  end: 2024-12-31
  timezone: America/New_York
"""


def test_load_valid_config(tmp_path):
    cfg = load_run_config(_write_config(tmp_path, VALID))
    assert cfg.run_id == "smoke"
    assert cfg.project == "behavioral_telehealth"
    assert cfg.seed.master == 7
    assert cfg.simulation_period.days == 366  # 2024 is a leap year


def test_invalid_period_rejected(tmp_path):
    bad = """
run_id: smoke
project: behavioral_telehealth
simulation_period:
  start: 2024-06-01
  end: 2024-01-01
"""
    with pytest.raises(ConfigError):
        load_run_config(_write_config(tmp_path, bad))


def test_unknown_field_rejected(tmp_path):
    bad = """
run_id: smoke
project: behavioral_telehealth
bogus_field: true
simulation_period:
  start: 2024-01-01
  end: 2024-12-31
"""
    with pytest.raises(ConfigError):
        load_run_config(_write_config(tmp_path, bad))


def test_config_hash_stable_and_sensitive(tmp_path):
    p = _write_config(tmp_path, VALID)
    cfg1 = load_run_config(p)
    cfg2 = load_run_config(p)
    assert config_hash(cfg1) == config_hash(cfg2)

    cfg3 = cfg1.model_copy(deep=True)
    cfg3.seed.master = 8
    assert config_hash(cfg1) != config_hash(cfg3)


def test_simulation_period_tz():
    period = SimulationPeriod(start="2024-01-01", end="2024-01-31")
    assert period.tz.key == "America/New_York"
    assert period.days == 31
