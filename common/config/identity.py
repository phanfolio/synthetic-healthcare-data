"""Canonical run identity: a hash of config + period + seed + defects (CO-1).

One implementation shared by both projects instead of per-pipeline copies.
"""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

if TYPE_CHECKING:  # pragma: no cover - typing only
    from common.config.models import DefectConfig, SimulationPeriod


def run_identity(
    config: BaseModel,
    period: SimulationPeriod,
    seed: int,
    defects: DefectConfig | None,
) -> tuple[str, str]:
    """Return ``(run_id, config_hash)`` for a generation run.

    The hash covers everything that changes generated content: the model
    configuration, the simulated period, the seed, and the defect rates.
    """
    payload: dict[str, Any] = {
        "config": config.model_dump(mode="json"),
        "period": period.model_dump(mode="json"),
        "seed": seed,
        "defects": defects.model_dump(mode="json") if defects is not None else None,
    }
    canonical = json.dumps(payload, sort_keys=True, default=str)
    config_hash = hashlib.sha256(canonical.encode()).hexdigest()
    return f"{seed}-{config_hash[:8]}", config_hash
