from __future__ import annotations

import pickle
from datetime import date
from pathlib import Path

from pydantic import BaseModel


class Checkpoint(BaseModel):
    """Metadata accompanying a persisted simulation checkpoint."""

    run_id: str
    project: str
    config_hash: str
    event_count: int
    period_start: date
    period_end: date


def save_checkpoint(
    path: Path,
    checkpoint: Checkpoint,
    rng_state: dict,
    state_snapshot: dict,
) -> None:
    """Persist simulation state (RNG position, entity state, metadata) to a binary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        pickle.dump(
            {
                "meta": checkpoint.model_dump(),
                "rng": rng_state,
                "state": state_snapshot,
            },
            fh,
        )


def load_checkpoint(path: Path) -> dict:
    """Read a checkpoint back into a dict with keys meta/rng/state."""
    with path.open("rb") as fh:
        return pickle.load(fh)
