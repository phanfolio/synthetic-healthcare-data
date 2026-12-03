"""Ground-truth/landing batch validation for engine runs (PLAN §9 seed).

M2 scope: catalog-driven structural checks (PK, unique keys, required, dtype,
domain, FK) against the batches under ``outputs/<project>/``. M5's
``reconcile`` extends this with defect-manifest reconciliation, and the slow
suite adds the statistical bands (§9.9).
"""

from __future__ import annotations

import weakref
from datetime import date, timedelta
from typing import Any

import polars as pl

from common.contract import layout
from common.contract.batch import batch_id_for
from common.engine.runner import ProjectRunner
from common.validation.catalog_checks import KnownKeys, check_catalog_frame
from common.validation.report import ValidationReport


def _read_parquet(storage: Any, rel: str) -> pl.DataFrame:
    import io

    return pl.read_parquet(io.BytesIO(storage.read_bytes(rel)))


def _read_frames(runner: ProjectRunner, batch_date: date) -> dict[str, pl.DataFrame]:
    batch_id = batch_id_for(runner.run.prefix, batch_date)
    frames: dict[str, pl.DataFrame] = {}
    for name, spec in runner.defn.catalog.items():
        if spec.status != "implemented":
            continue
        rel = layout.ground_truth_part(spec.source_system, name, batch_date, batch_id)
        if not runner.storage.exists(rel):
            continue
        frames[name] = _read_parquet(runner.storage, rel)
    return frames


class _Cursor:
    """Cumulative parent keys through ``last`` (inclusive)."""

    def __init__(self, runner: ProjectRunner) -> None:
        self.keys = KnownKeys(runner.defn.catalog)
        self.last: date | None = None


# One cursor per runner so a day-by-day caller (profiler, ``shd validate`` loops)
# stays linear: the cursor advances when asked for the next consecutive day and
# is rebuilt from day 0 otherwise.
_CURSORS: weakref.WeakKeyDictionary[ProjectRunner, _Cursor] = weakref.WeakKeyDictionary()


def _keys_before(runner: ProjectRunner, batch_date: date) -> KnownKeys:
    """Parent keys delivered in every batch strictly before ``batch_date``."""
    cur = _CURSORS.get(runner)
    if cur is not None and cur.last is not None and cur.last >= batch_date:
        cur = None
    if cur is None:
        cur = _Cursor(runner)
        _CURSORS[runner] = cur
    # Day 0 of the run is start_date - 1 (initial snapshots/reference images).
    day = (
        cur.last + timedelta(days=1)
        if cur.last is not None
        else runner.run.simulation.start_date - timedelta(days=1)
    )
    while day < batch_date:
        cur.keys.update(_read_frames(runner, day))
        cur.last = day
        day += timedelta(days=1)
    return cur.keys


def validate_batch(runner: ProjectRunner, batch_date: date) -> ValidationReport:
    """Validate one day's delivered ground truth against the catalog.

    FKs resolve against this batch's frames plus every parent key delivered in
    earlier batches (see :class:`KnownKeys`); PK uniqueness is per row-version.
    """
    report = ValidationReport()
    frames = _read_frames(runner, batch_date)
    known = _keys_before(runner, batch_date)
    for name, frame in frames.items():
        spec = runner.defn.catalog[name]
        report.add_all(
            check_catalog_frame(frame, spec, parents=frames, known_keys=known.as_mapping())
        )
    return report


def validate_full(runner: ProjectRunner) -> dict[date, ValidationReport]:
    """Validate every delivered batch (day 0 through ``through_day``), linearly."""
    through = runner.status().get("through_day")
    if not through:
        raise SystemExit("no batches delivered yet; run `shd init` first")
    out: dict[date, ValidationReport] = {}
    day = runner.run.simulation.start_date - timedelta(days=1)
    last = date.fromisoformat(str(through))
    while day <= last:
        out[day] = validate_batch(runner, day)
        day += timedelta(days=1)
    return out


def validate_latest(runner: ProjectRunner, batch: str | None = None) -> ValidationReport:
    """Validate the most recent delivered batch, or a specific one."""
    if batch is not None:
        return validate_batch(runner, date.fromisoformat(batch))
    status = runner.status()
    through = status.get("through_day")
    if not through:
        raise SystemExit("no batches delivered yet; run `shd init` first")
    return validate_batch(runner, date.fromisoformat(str(through)))
