from __future__ import annotations

from datetime import date

from common.simulation.checkpoint import Checkpoint, load_checkpoint, save_checkpoint
from common.simulation.rng import RNGManager


def test_checkpoint_roundtrip(tmp_path):
    rng = RNGManager(42)
    rng.stream("s").standard_normal(3)
    state = {"patient": {"P1": {"age": 30}}}

    checkpoint = Checkpoint(
        run_id="run-1",
        project="behavioral_telehealth",
        config_hash="abc123",
        event_count=5,
        period_start=date(2024, 1, 1),
        period_end=date(2024, 12, 31),
    )
    path = tmp_path / "checkpoints" / "run-1.pkl"
    save_checkpoint(path, checkpoint, rng.state(), state)

    data = load_checkpoint(path)
    assert data["meta"]["run_id"] == "run-1"
    assert data["meta"]["event_count"] == 5
    assert data["state"]["patient"]["P1"]["age"] == 30

    restored = RNGManager(42)
    restored.restore(data["rng"])
    assert (
        restored.stream("s").standard_normal(2).tolist()
        == rng.stream("s").standard_normal(2).tolist()
    )
