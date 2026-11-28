from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from .models import RunConfig


class ConfigError(Exception):
    """Raised when a configuration file is missing or invalid."""


def load_yaml(path: Path) -> dict[str, Any]:
    """Load a YAML file into a mapping (empty mapping if the file is empty)."""
    if not path.exists():
        raise ConfigError(f"config file not found: {path}")
    with path.open() as fh:
        data = yaml.safe_load(fh)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"expected a mapping at the top level of {path}")
    return data


def load_run_config(path: Path) -> RunConfig:
    """Load and validate a run configuration from YAML."""
    data = load_yaml(path)
    try:
        return RunConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"invalid config {path}: {exc}") from exc


def config_hash(config: RunConfig) -> str:
    """Deterministic SHA-256 of a validated run config (for reproducibility metadata)."""
    return hashlib.sha256(config.model_dump_json().encode()).hexdigest()
