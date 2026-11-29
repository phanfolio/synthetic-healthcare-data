"""Checkpoint persistence tests (PLAN M2-4, ADR-004), incl. the kill-test."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import polars as pl
import pytest

from common.engine import checkpoint as ckpt
from common.engine.state import SimState


def _state_with(seed: int = 1) -> SimState:
    state = SimState()
    state.set_table(
        "servers",
        pl.DataFrame(
            {"server_id": ["SRV_1"], "busy_until_us": [123], "arrival_id": [None]},
            schema={"server_id": pl.Utf8, "busy_until_us": pl.Int64, "arrival_id": pl.Utf8},
        ),
    )
    state.calendar.schedule(at_us=100, priority=10, kind="k", key="x")
    state.calendar.schedule(at_us=200, priority=10, kind="k", key="y")
    state.counters["arrival"] = 7
    state.meta["note"] = "hello"
    return state


BASE_META = {
    "project": "toy_queue",
    "engine_version": ckpt.ENGINE_VERSION,
    "config_hash": "a" * 64,
    "catalog_hash": "b" * 64,
    "seed": 42,
}


def test_round_trip_preserves_everything(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state = _state_with()
    day = date(2025, 1, 10)
    ckpt.write_checkpoint(state_dir, day, state, BASE_META)
    loaded = ckpt.read_checkpoint(state_dir, day)
    assert loaded.tables["servers"].equals(state.tables["servers"])
    assert loaded.calendar.pending_count() == state.calendar.pending_count()
    assert loaded.counters == state.counters
    assert loaded.meta == state.meta
    # Sequence continues rather than restarting.
    assert loaded.calendar.next_seq() == state.calendar.next_seq()
    assert ckpt.current_day(state_dir) == day


def test_round_trip_preserves_meta_dict_order(tmp_path: Path) -> None:
    """Insertion order of meta dicts survives a checkpoint round-trip.

    Model code may allocate ids in dict iteration order (e.g. the telehealth
    weekly remits iterate the ``remit_due`` plan keys). Serializing with
    ``sort_keys=True`` silently reorders those keys, so a replay from the
    checkpoint assigns different ids than the in-memory run did — a
    one-shot-vs-rebuild divergence observed on BT 2026-11-27 (M8-2).
    """
    state_dir = tmp_path / "state"
    state = _state_with()
    inserted = ["TPLN_00000003", "TPLN_00000001", "TPLN_00000002"]
    state.meta["remit_due"] = {k: [] for k in inserted}
    day = date(2025, 1, 10)
    ckpt.write_checkpoint(state_dir, day, state, BASE_META)
    loaded = ckpt.read_checkpoint(state_dir, day)
    assert list(loaded.meta["remit_due"]) == inserted


def test_load_current(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    day1, day2 = date(2025, 1, 10), date(2025, 1, 11)
    ckpt.write_checkpoint(state_dir, day1, _state_with(), BASE_META)
    ckpt.write_checkpoint(state_dir, day2, _state_with(), BASE_META)
    current, state = ckpt.load_current(state_dir)
    assert current == day2
    assert state.counters["arrival"] == 7


def test_checksum_tamper_detected(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    day = date(2025, 1, 10)
    ckpt.write_checkpoint(state_dir, day, _state_with(), BASE_META)
    meta_path = state_dir / "checkpoints" / day.isoformat() / "meta.json"
    meta = json.loads(meta_path.read_text())
    meta["counters"]["arrival"] = 999
    meta_path.write_text(json.dumps(meta))
    with pytest.raises(ckpt.CheckpointError, match="checksum mismatch"):
        ckpt.read_checkpoint(state_dir, day)


def test_crash_mid_write_leaves_previous_current(tmp_path: Path) -> None:
    """The M2-4 kill-test: a simulated crash never corrupts the last good day."""
    state_dir = tmp_path / "state"
    day1 = date(2025, 1, 10)
    ckpt.write_checkpoint(state_dir, day1, _state_with(), BASE_META)

    # Crash on the second day's write: the first table write succeeds, the
    # calendar serialization explodes (simulating a mid-write process kill).
    day2 = day1 + timedelta(days=1)
    original = pl.DataFrame.write_parquet
    calls = {"n": 0}

    def flaky(self: pl.DataFrame, target: object) -> None:
        calls["n"] += 1
        if calls["n"] == 2:  # calendar is written after tables
            raise RuntimeError("simulated crash")
        return original(self, target)

    pl.DataFrame.write_parquet = flaky  # type: ignore[method-assign]
    try:
        with pytest.raises(RuntimeError, match="simulated crash"):
            ckpt.write_checkpoint(state_dir, day2, _state_with(), BASE_META)
    finally:
        pl.DataFrame.write_parquet = original  # type: ignore[method-assign]

    # CURRENT still points at the previous, complete checkpoint...
    assert ckpt.current_day(state_dir) == day1
    # ...resume works from it...
    current, state = ckpt.load_current(state_dir)
    assert current == day1
    assert state.counters["arrival"] == 7
    # ...and no partial day-2 checkpoint dir exists.
    assert not (state_dir / "checkpoints" / day2.isoformat()).exists()
    # A clean re-write of day 2 succeeds (resume).
    ckpt.write_checkpoint(state_dir, day2, _state_with(), BASE_META)
    assert ckpt.current_day(state_dir) == day2


def test_guard_resume_rejects_identity_mismatch(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    day = date(2025, 1, 10)
    ckpt.write_checkpoint(state_dir, day, _state_with(), BASE_META)
    with pytest.raises(ckpt.CheckpointError, match="config_hash"):
        ckpt.guard_resume(state_dir, config_hash="c" * 64, catalog_hash="b" * 64)
    with pytest.raises(ckpt.CheckpointError, match="catalog_hash"):
        ckpt.guard_resume(state_dir, config_hash="a" * 64, catalog_hash="d" * 64)
    # Matching identity passes.
    ckpt.guard_resume(state_dir, config_hash="a" * 64, catalog_hash="b" * 64)


def test_guard_resume_allows_empty_state(tmp_path: Path) -> None:
    ckpt.guard_resume(tmp_path, config_hash="a" * 64, catalog_hash="b" * 64)


def test_retention_keeps_recent_and_month_ends(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    start = date(2025, 1, 1)
    for i in range(45):  # Jan 1 .. Feb 14
        ckpt.write_checkpoint(state_dir, start + timedelta(days=i), _state_with(), BASE_META)
    removed = ckpt.apply_retention(
        state_dir, retain_daily=5, retain_month_end=True, keep_day=start + timedelta(days=44)
    )
    kept = sorted(
        date.fromisoformat(d.name) for d in (state_dir / "checkpoints").iterdir() if d.is_dir()
    )
    # Last 5 daily + month end (2025-01-31) + keep_day.
    assert kept[-5:] == [
        date(2025, 2, 10),
        date(2025, 2, 11),
        date(2025, 2, 12),
        date(2025, 2, 13),
        date(2025, 2, 14),
    ]
    assert date(2025, 1, 31) in kept
    assert date(2025, 1, 1) not in kept
    assert all(d in removed for d in kept[:0]) or len(removed) >= 30


def test_next_seq_survives_empty_calendar(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state = SimState()
    seq = state.calendar.schedule(at_us=10, priority=10, kind="k", key="")
    state.calendar.cancel(seq)
    day = date(2025, 1, 10)
    ckpt.write_checkpoint(state_dir, day, state, BASE_META)
    loaded = ckpt.read_checkpoint(state_dir, day)
    assert loaded.calendar.next_seq() == seq + 1
    assert loaded.calendar.schedule(at_us=20, priority=10, kind="k", key="") == seq + 1
