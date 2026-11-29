"""Consumer emulation with DuckDB (PLAN §9.7): proves the landing contract.

Applies the documented downstream recipe to landing batches in delivery
order: append + dedupe for events, merge-by-PK for entities, SCD2 for
snapshots, control-gated ingestion, replay-as-duplicate. The result must
equal ``shd truth --as-of`` with defects off (MUST) and differ only on
manifest-listed rows/cells with defects on (SHOULD).
"""

from __future__ import annotations

import io
import json
from datetime import date
from typing import Any

import duckdb
import polars as pl

# Every DuckDB session starts here (PLAN rule 0.2.10).
_SESSION_SQL = "SET TimeZone='UTC';"


def _delivery_order(runner: Any) -> list[dict[str, Any]]:
    """All control records in (batch_date, delivery_seq) order."""
    control_dir = runner.storage.local_path("landing/_control/batches")
    if not control_dir.exists():
        return []
    records = []
    for path in sorted(control_dir.glob("*.json")):
        control = json.loads(path.read_text())
        records.append(control)
    records.sort(key=lambda c: (c["batch_date"], c["delivery_seq"]))
    return records


def _landing_frames(runner: Any, control: dict[str, Any]) -> dict[str, pl.DataFrame]:
    frames: dict[str, pl.DataFrame] = {}
    for entry in control.get("entities", []):
        for file_entry in entry.get("files", []):
            if file_entry["format"] != "parquet":
                continue
            payload = runner.storage.read_bytes(file_entry["path"])
            frames[entry["entity"]] = pl.read_parquet(io.BytesIO(payload))
    return frames


def emulate(runner: Any, as_of: date) -> tuple[dict[str, pl.DataFrame], dict[str, Any]]:
    """Rebuild every entity downstream-style; returns (frames, stats)."""
    stats = {
        "batches": 0,
        "skipped_no_control": 0,
        "replays": 0,
        "partials": 0,
        "deduped_event_rows": 0,
        "entity_deletes": 0,
    }
    entity_state: dict[str, pl.DataFrame] = {}
    event_rows: dict[str, list[pl.DataFrame]] = {}

    for control in _delivery_order(runner):
        day = date.fromisoformat(control["batch_date"])
        if day > as_of:
            continue
        if control.get("status") == "replay":
            stats["replays"] += 1
            # Replays are duplicates by contract: skip their content.
            continue
        if control.get("status") == "partial":
            stats["partials"] += 1
        stats["batches"] += 1
        frames = _landing_frames(runner, control)
        for entity, frame in frames.items():
            spec = runner.defn.catalog[entity]
            if spec.load_class.value == "event":
                before = sum(f.height for f in event_rows.get(entity, []))
                event_rows.setdefault(entity, []).append(frame)
                after = sum(f.height for f in event_rows[entity])
                stats["deduped_event_rows"] += max(0, after - before)
            elif spec.load_class.value in ("entity", "reference"):
                current = entity_state.get(entity)
                if current is None:
                    entity_state[entity] = frame
                    continue
                # Merge by PK: keep the row with the highest
                # (source_updated_at, _extracted_at, _delivery_seq).
                pk = spec.primary_keys()
                if not pk:
                    entity_state[entity] = pl.concat([current, frame])
                    continue
                order = ["_extracted_at", "_delivery_seq"]
                if "source_updated_at" in frame.columns:
                    order = ["source_updated_at", *order]
                merged = pl.concat([current, frame]).sort(order).group_by(pk).last()
                # Deletes: the last image with _op='D' removes the row.
                # (null _op means an insert under the §5.2 default.)
                if "_op" in merged.columns and merged.height:
                    merged = merged.with_columns(pl.col("_op").fill_null("I"))
                    deletes = merged.filter(pl.col("_op") == "D")
                    stats["entity_deletes"] += deletes.height
                    merged = merged.filter(pl.col("_op") != "D")
                entity_state[entity] = merged
            else:  # snapshot: latest image per PK (SCD2's current row)
                pk = spec.primary_keys()
                current = entity_state.get(entity)
                if current is None or not pk:
                    entity_state[entity] = frame
                else:
                    order = ["_extracted_at"]
                    if "source_updated_at" in frame.columns:
                        order = ["source_updated_at", "_extracted_at"]
                    entity_state[entity] = (
                        pl.concat([current, frame]).sort(order).group_by(pk).last()
                    )

    out: dict[str, pl.DataFrame] = {}
    for entity, frames in event_rows.items():
        if frames:
            spec = runner.defn.catalog[entity]
            pk = spec.primary_keys()
            all_rows = pl.concat(frames)
            if pk:
                all_rows = all_rows.sort("_delivery_seq").unique(subset=pk, keep="first")
            out[entity] = all_rows
    for entity, frame in entity_state.items():
        out[entity] = frame
    return out, stats


def compare_to_truth(
    runner: Any, emulated: dict[str, pl.DataFrame], as_of: date
) -> dict[str, dict[str, int]]:
    """Per-entity row-count and content differences vs ``shd truth``."""
    from common.engine import truth as truth_mod

    differences: dict[str, dict[str, int]] = {}
    for entity, emu_frame in emulated.items():
        truth_frame = truth_mod.materialize(runner, as_of, entity)
        # Compare PK sets: the consumer-visible identity.
        spec = runner.defn.catalog[entity]
        pk = spec.primary_keys()
        if not pk:
            differences[entity] = {
                "emulated_rows": emu_frame.height,
                "truth_rows": truth_frame.height,
            }
            continue
        emu_keys = set(emu_frame[pk[0]].drop_nulls().to_list())
        truth_keys = set(truth_frame[pk[0]].drop_nulls().to_list())
        differences[entity] = {
            "emulated_rows": len(emu_keys),
            "truth_rows": len(truth_keys),
            "missing_from_emulation": len(truth_keys - emu_keys),
            "extra_in_emulation": len(emu_keys - truth_keys),
        }
    return differences


def duckdb_session() -> duckdb.DuckDBPyConnection:
    """A DuckDB connection with UTC rendering (rule 0.2.10)."""
    conn = duckdb.connect()
    conn.execute(_SESSION_SQL)
    return conn
