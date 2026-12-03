"""``shd truth`` (ADR-007): materialize an entity as of a day from ground truth.

Entity-class tables rebuild to the latest row per primary key from batches up
to and including ``as_of`` (ordered by ``source_updated_at``); event-class
tables concatenate all rows up to ``as_of``. This is what downstream consumer
emulation compares against (PLAN §9.7).
"""

from __future__ import annotations

from datetime import date, timedelta

import polars as pl

from common.contract import layout
from common.contract.batch import batch_id_for
from common.engine.runner import ProjectRunner
from common.schemas.dataset import LoadClass


def materialize(runner: ProjectRunner, as_of: date, entity: str) -> pl.DataFrame:
    spec = runner.defn.catalog.get(entity)
    if spec is None or spec.status != "implemented":
        raise SystemExit(f"unknown or unimplemented entity {entity!r}")

    frames: list[pl.DataFrame] = []
    day = runner.run.simulation.start_date - timedelta(days=1)
    status = runner.status()
    through = date.fromisoformat(str(status["through_day"])) if status["through_day"] else None
    target = min(as_of, through) if through else as_of
    # Start at the day-0 batch (start_date - 1): initial snapshots and
    # reference images live there, and they are part of "as of D".
    while day < target:
        day += timedelta(days=1)
        batch_id = batch_id_for(runner.run.prefix, day)
        rel = layout.ground_truth_part(spec.source_system, entity, day, batch_id)
        if runner.storage.exists(rel):
            import io

            frames.append(pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel))))
    # The day-0 batch itself (start_date - 1) must be included too.
    day0 = runner.run.simulation.start_date - timedelta(days=1)
    if day0 <= (as_of if through is None else min(as_of, through)):
        batch_id = batch_id_for(runner.run.prefix, day0)
        rel = layout.ground_truth_part(spec.source_system, entity, day0, batch_id)
        if runner.storage.exists(rel):
            import io

            frames.insert(0, pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel))))

    if not frames:
        return pl.DataFrame(schema=spec.polars_schema())

    if spec.load_class is LoadClass.event:
        return pl.concat(frames).sort("occurred_at")

    # entity/snapshot/reference: latest image per PK by source_updated_at.
    merged = pl.concat(frames)
    order_col = "source_updated_at" if "source_updated_at" in merged.columns else "_extracted_at"
    pk = spec.primary_keys()
    # _extracted_at breaks ties: weekly snapshot images repeat a PK with equal
    # (null) source_updated_at, and the newest delivery must win.
    order = [order_col, "_delivery_seq"]
    if "_extracted_at" not in order:
        order.append("_extracted_at")
    return merged.sort(order, maintain_order=True).group_by(pk, maintain_order=True).last().sort(pk)
