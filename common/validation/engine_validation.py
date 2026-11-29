"""Ground-truth/landing batch validation for engine runs (PLAN §9 seed).

M2 scope: catalog-driven structural checks (PK, unique keys, required, dtype,
domain, FK) against the batches under ``outputs/<project>/``. M5's
``reconcile`` extends this with defect-manifest reconciliation, and the slow
suite adds the statistical bands (§9.9).
"""

from __future__ import annotations

from datetime import date
from typing import Any

import polars as pl

from common.contract import layout
from common.contract.batch import batch_id_for
from common.engine.runner import ProjectRunner
from common.validation.catalog_checks import check_catalog_frame
from common.validation.report import ValidationReport


def _read_parquet(storage: Any, rel: str) -> pl.DataFrame:
    import io

    return pl.read_parquet(io.BytesIO(storage.read_bytes(rel)))


def validate_batch(runner: ProjectRunner, batch_date: date) -> ValidationReport:
    """Validate one day's delivered ground truth against the catalog."""
    report = ValidationReport()
    batch_id = batch_id_for(runner.run.prefix, batch_date)
    frames: dict[str, pl.DataFrame] = {}
    for name, spec in runner.defn.catalog.items():
        if spec.status != "implemented":
            continue
        rel = layout.ground_truth_part(spec.source_system, name, batch_date, batch_id)
        if not runner.storage.exists(rel):
            continue
        frames[name] = _read_parquet(runner.storage, rel)
    for name, frame in frames.items():
        spec = runner.defn.catalog[name]
        report.add_all(check_catalog_frame(frame, spec, parents=frames))
    return report


def validate_latest(runner: ProjectRunner, batch: str | None = None) -> ValidationReport:
    """Validate the most recent delivered batch, or a specific one."""
    if batch is not None:
        return validate_batch(runner, date.fromisoformat(batch))
    status = runner.status()
    through = status.get("through_day")
    if not through:
        raise SystemExit("no batches delivered yet; run `shd init` first")
    return validate_batch(runner, date.fromisoformat(str(through)))
