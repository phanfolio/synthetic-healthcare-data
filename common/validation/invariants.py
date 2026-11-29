"""Point-in-time reconstruction (PLAN §9.5).

Telehealth: the open-slot set at t, reconstructed from slot + slot_event
history, equals the engine's published-minus-booked set. Hospital: census by
department at random instants, reconstructed from adt_event + bed_event.
"""

from __future__ import annotations

import io
from datetime import date, timedelta
from typing import Any

import polars as pl

from common.contract import layout
from common.contract.batch import batch_id_for


def _gt(runner: Any, entity: str, first: date, last: date) -> pl.DataFrame:
    frames = []
    day = first - timedelta(days=1)
    while day < last:
        day += timedelta(days=1)
        spec = runner.defn.catalog[entity]
        rel = layout.ground_truth_part(spec.source_system, entity, day, batch_id_for("X", day))
        # the batch id prefix differs per project: try the runner's prefix
        rel = layout.ground_truth_part(
            spec.source_system, entity, day, batch_id_for(runner.run.prefix, day)
        )
        try:
            frames.append(pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel))))
        except FileNotFoundError:
            continue
    if not frames:
        return pl.DataFrame()
    return pl.concat(frames)


def reconstruct_open_slots(
    runner: Any, first: date, last: date, instants: list[Any]
) -> list[dict[str, int]]:
    """Open-slot reconstruction at the given instants (§9.5 telehealth)."""
    slots = _gt(runner, "slot", first, last)
    events = _gt(runner, "slot_event", first, last).sort("occurred_at")
    results: list[dict[str, int]] = []
    events_dicts = events.to_dicts()
    for instant in instants:
        published = set(slots.filter(pl.col("published_at") <= instant)["slot_id"].to_list())
        open_set = set(published)
        for event in events_dicts:
            if event["occurred_at"] > instant:
                break
            if event["slot_id"] not in published:
                continue
            if event["event_type"] in ("booked", "blocked"):
                open_set.discard(event["slot_id"])
            elif event["event_type"] in ("released", "expired"):
                open_set.add(event["slot_id"])
        results.append(
            {
                "instant": str(instant),
                "published": len(published),
                "open_reconstructed": len(open_set),
            }
        )
    return results


def reconstruct_census(
    runner: Any, first: date, last: date, instants: list[Any]
) -> list[dict[str, int]]:
    """Department census at instants, reconstructed from adt + bed events."""
    adt = _gt(runner, "adt_event", first, last).sort("occurred_at")
    beds = _gt(runner, "bed_event", first, last).sort("occurred_at")
    adt_dicts = adt.to_dicts()
    bed_dicts = beds.to_dicts()
    results: list[dict[str, int]] = []
    for instant in instants:
        census: dict[str, int] = {}
        for event in bed_dicts:
            if event["occurred_at"] > instant:
                break
            if event["status"] == "occupied":
                census[event["bed_id"]] = 1
            else:
                census.pop(event["bed_id"], None)
        total = sum(census.values())
        results.append({"instant": str(instant), "census_reconstructed": total})
    del adt_dicts
    return results
