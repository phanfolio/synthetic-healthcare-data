"""Checkpoint persistence (ADR-004): tables + calendar + counters, no pickle.

Layout under ``outputs/<project>/state/``::

    state/
      CURRENT                       # text: last complete checkpoint day
      checkpoints/<YYYY-MM-DD>/
        meta.json                   # identity + counters + through_day
        calendar.parquet
        tables/<name>.parquet
        CHECKSUMS.json              # sha256 per file

Atomicity: everything is written to ``checkpoints/.tmp-<day>/`` first, fsynced,
renamed into place, and only then is ``CURRENT`` updated (also atomically). A
crash mid-write therefore leaves ``CURRENT`` pointing at the previous day.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import polars as pl

from common.engine.state import SimState
from common.simulation.kernel import EventCalendar

ENGINE_VERSION = "1.0.0"

_META_FIELDS = ("project", "engine_version", "config_hash", "catalog_hash", "seed")


class CheckpointError(RuntimeError):
    """Raised when a checkpoint is missing, corrupt or fails its guards."""


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:  # pragma: no cover - platform dependent
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_checkpoint(
    state_dir: Path,
    through_day: date,
    state: SimState,
    base_meta: dict[str, Any],
) -> Path:
    """Persist ``state`` at ``through_day`` atomically; returns the day dir."""
    checkpoints = state_dir / "checkpoints"
    checkpoints.mkdir(parents=True, exist_ok=True)
    tmp = checkpoints / f".tmp-{through_day.isoformat()}"
    if tmp.exists():
        import shutil

        shutil.rmtree(tmp)
    tables_dir = tmp / "tables"
    tables_dir.mkdir(parents=True)

    meta = {
        **{k: base_meta[k] for k in _META_FIELDS if k in base_meta},
        "through_day": through_day.isoformat(),
        "counters": dict(state.counters),
        "calendar_next_seq": state.calendar.next_seq(),
        "state_meta": state.meta,
        "created_at": datetime.now(ZoneInfo("UTC")).isoformat(),
    }
    # Insertion order is part of the model's semantics: some allocations
    # iterate checkpointed dicts (e.g. the BT weekly remits walk the
    # ``remit_due`` plan keys), so sorting keys here would make a replay
    # from this checkpoint assign different ids than the in-memory run
    # (found as a one-shot vs rebuild divergence, M8-2). JSON preserves
    # dict insertion order; ``sort_keys=True`` must not come back.
    (tmp / "meta.json").write_text(json.dumps(meta, default=str))

    calendar_path = tmp / "calendar.parquet"
    state.calendar.to_frame().write_parquet(calendar_path)

    checksums: dict[str, str] = {}
    for name, frame in sorted(state.tables.items()):
        rel = f"tables/{name}.parquet"
        frame.write_parquet(tmp / rel)
        checksums[rel] = _sha256_file(tmp / rel)
    checksums["calendar.parquet"] = _sha256_file(calendar_path)
    checksums["meta.json"] = _sha256_file(tmp / "meta.json")
    (tmp / "CHECKSUMS.json").write_text(json.dumps(checksums, sort_keys=True, indent=2))
    _fsync_dir(tables_dir)
    _fsync_dir(tmp)

    final = checkpoints / through_day.isoformat()
    if final.exists():
        import shutil

        shutil.rmtree(final)
    os.replace(tmp, final)
    _fsync_dir(checkpoints)

    # CURRENT is updated last: its presence at day D proves day D is complete.
    current = state_dir / "CURRENT"
    current_tmp = state_dir / ".CURRENT.tmp"
    current_tmp.write_text(through_day.isoformat())
    os.replace(current_tmp, current)
    return final


def read_checkpoint(state_dir: Path, day: date) -> SimState:
    """Load the checkpoint at ``day``; verifies checksums."""
    day_dir = state_dir / "checkpoints" / day.isoformat()
    if not day_dir.exists():
        raise CheckpointError(f"no checkpoint at {day.isoformat()}")
    return _load_dir(day_dir)


def _sha256_file(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_dir(day_dir: Path) -> SimState:
    checks = json.loads((day_dir / "CHECKSUMS.json").read_text())
    for rel, want in checks.items():
        got = _sha256_file(day_dir / rel)
        if got != want:
            raise CheckpointError(f"checksum mismatch for {day_dir.name}/{rel}")
    meta = json.loads((day_dir / "meta.json").read_text())

    calendar = EventCalendar.from_frame(
        pl.read_parquet(day_dir / "calendar.parquet"),
        next_seq=int(meta.get("calendar_next_seq", 1)),
    )
    tables: dict[str, pl.DataFrame] = {}
    tables_dir = day_dir / "tables"
    if tables_dir.exists():
        for pq in sorted(tables_dir.glob("*.parquet")):
            tables[pq.stem] = pl.read_parquet(pq)

    state = SimState(
        tables=tables,
        calendar=calendar,
        counters={k: int(v) for k, v in meta.get("counters", {}).items()},
        # NOTE: never fold the loaded meta.json back into state.meta — it
        # embeds state_meta and would create a self-referencing structure
        # that breaks the next checkpoint's JSON serialization.
        meta=meta.get("state_meta", {}),
    )
    return state


def current_day(state_dir: Path) -> date | None:
    """The day named by ``CURRENT``, or None if no checkpoint exists."""
    current = state_dir / "CURRENT"
    if not current.exists():
        return None
    text = current.read_text().strip()
    return date.fromisoformat(text) if text else None


def load_current(state_dir: Path) -> tuple[date, SimState]:
    """Load the CURRENT checkpoint; error clearly when absent."""
    day = current_day(state_dir)
    if day is None:
        raise CheckpointError(f"no CURRENT checkpoint under {state_dir}")
    return day, read_checkpoint(state_dir, day)


def guard_resume(
    state_dir: Path,
    *,
    config_hash: str,
    catalog_hash: str,
) -> None:
    """Refuse resume on identity mismatch (ADR-004), with a precise message."""
    day = current_day(state_dir)
    if day is None:
        return
    meta = json.loads((state_dir / "checkpoints" / day.isoformat() / "meta.json").read_text())
    mismatches = []
    if meta.get("config_hash") != config_hash:
        mismatches.append(
            f"config_hash {meta.get('config_hash', '?')[:12]}… -> {config_hash[:12]}…"
        )
    if meta.get("catalog_hash") != catalog_hash:
        mismatches.append(
            f"catalog_hash {meta.get('catalog_hash', '?')[:12]}… -> {catalog_hash[:12]}…"
        )
    if meta.get("engine_version") != ENGINE_VERSION:
        mismatches.append(f"engine_version {meta.get('engine_version', '?')} -> {ENGINE_VERSION}")
    if mismatches:
        raise CheckpointError(
            "checkpoint identity mismatch: "
            + "; ".join(mismatches)
            + " (use --allow-config-change to override, which records the change)"
        )


def apply_retention(
    state_dir: Path, *, retain_daily: int, retain_month_end: bool, keep_day: date
) -> list[date]:
    """Delete old checkpoints; returns the removed days.

    Keeps the last ``retain_daily`` daily checkpoints, all month-end days
    (when ``retain_month_end``), and never removes ``keep_day``/CURRENT.
    """
    checkpoints = state_dir / "checkpoints"
    if not checkpoints.exists():
        return []
    days = sorted(date.fromisoformat(d.name) for d in checkpoints.iterdir() if d.is_dir())
    if not days:
        return []
    current = current_day(state_dir)
    month_ends = {d for d in days if _is_month_end(d)}
    keep = set(days[-retain_daily:] if retain_daily > 0 else [])
    keep.add(keep_day)
    if current is not None:
        keep.add(current)
    if retain_month_end:
        keep |= month_ends
    removed = [d for d in days if d not in keep]
    import shutil

    for d in removed:
        shutil.rmtree(checkpoints / d.isoformat())
    return removed


def _is_month_end(day: date) -> bool:
    return month_end(day)


def month_end(day: date) -> bool:
    """True when ``day`` is the last day of its month."""
    next_day = day + timedelta(days=1)
    return next_day.day == 1
