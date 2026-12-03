"""Runner: init / advance / rebuild / status (PLAN M2-6, ADR-011).

``advance --through`` is a catch-up loop over every missing day; a no-op when
already there. ``rebuild --from`` restores the checkpoint for ``from - 1``,
re-runs the days, and asserts identical content hashes for already-delivered
batches (the idempotency proof).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import polars as pl

from common.config.models import ProjectRunConfig
from common.contract import layout
from common.contract.batch import batch_id_for, build_control_record
from common.contract.hashing import content_hash
from common.engine.clock import day_bounds, extraction_at, to_us
from common.engine.engine import Ctx, Emissions, Engine
from common.engine.state import SimState
from common.exporters.batch_writer import BatchWriter, records_to_frame
from common.exporters.storage import Storage
from common.schemas.dataset import DatasetSpec, LoadClass
from common.simulation.rng import RNGManager

ENGINE_VERSION = "1.0.0"


def catalog_hash(catalog: dict[str, DatasetSpec]) -> str:
    """Stable hash of a catalog's declarations (resume guard, ADR-004)."""
    import hashlib

    payload: list[str] = []
    for name in sorted(catalog):
        spec = catalog[name]
        payload.append(f"{name}|{spec.source_system}|{spec.load_class.value}|{spec.native_format}")
        for f in sorted(spec.fields, key=lambda f: f.name):
            payload.append(
                f"  {f.name}|{f.dtype}|{f.required}|{f.primary_key}|{f.foreign_key}|{f.ts_role}"
            )
    return hashlib.sha256("\n".join(payload).encode()).hexdigest()


def _cache_name(entity: str) -> str:
    """State-table name of an entity's snapshot image (a safe Parquet filename)."""
    return f"_snapcache__{entity}"


def _cache_columns(spec: DatasetSpec) -> list[str]:
    return list(_cache_schema(spec))


def _cache_schema(spec: DatasetSpec) -> dict[str, pl.DataType]:
    """Business fields plus the snapshot class's source bookkeeping columns."""
    schema = spec.polars_schema()
    for col in ("source_created_at", "source_updated_at"):
        schema.setdefault(col, pl.Datetime("us", "UTC"))
    return schema


def _empty_cache(spec: DatasetSpec) -> pl.DataFrame:
    return pl.DataFrame(schema=_cache_schema(spec))


@dataclass
class ProjectDefinition:
    """What a project plugs into the runner (built per M3/M4, toy in M2).

    ``sync_state``/``revive_state`` bracket every checkpoint write: heavy
    meta stores (the ones that grow without bound) materialize into Parquet
    state tables and are excluded from meta.json (ADR-004).
    """

    name: str
    catalog: dict[str, DatasetSpec]
    build_engine: Callable[[ProjectRunConfig], Engine]
    init_state: Callable[[Ctx, ProjectRunConfig], Emissions]
    sync_state: Callable[[SimState], None] | None = None
    revive_state: Callable[[SimState], None] | None = None


@dataclass
class DaySummary:
    day: date
    entities: dict[str, int] = field(default_factory=dict)
    defect_rows: int = 0


class ProjectRunner:
    """Drives one project over the day-stepped engine."""

    def __init__(
        self,
        defn: ProjectDefinition,
        run_config: ProjectRunConfig,
        storage: Storage | None = None,
    ) -> None:
        self.defn = defn
        self.run = run_config
        self.home_tz = ZoneInfo(run_config.simulation.home_timezone)
        self.storage = storage or Storage(f"{run_config.output.root.rstrip('/')}/{defn.name}")
        self.writer = BatchWriter(self.storage, defn.name)
        self.engine = defn.build_engine(run_config)
        self.injector = None
        if run_config.defects.enabled:
            from common.defects.catalog import CATALOG_TYPES

            rates = run_config.defects.rates
            if rates:
                from common.defects.catalog import CatalogDefectInjector

                self.injector = CatalogDefectInjector(
                    rates,
                    variant_maps=run_config.defects.variant_maps or None,
                )
            self._catalog_types = set(CATALOG_TYPES)
        self._catalog_hash = catalog_hash(defn.catalog)

    # -- identity ------------------------------------------------------------

    def _base_meta(self) -> dict[str, Any]:
        return {
            "project": self.defn.name,
            "engine_version": ENGINE_VERSION,
            "config_hash": self.run.config_hash(),
            "catalog_hash": self._catalog_hash,
            "seed": self.run.seed,
        }

    def _rng(self) -> RNGManager:
        return RNGManager(self.run.seed)

    # -- init (day 0) ---------------------------------------------------------

    def init(self) -> DaySummary:
        """Create state at ``start_date - 1`` and write the day-0 batch."""
        day0 = self.run.simulation.start_date - timedelta(days=1)
        state = SimState()
        ctx = Ctx(
            day=day0,
            home_tz=self.home_tz,
            now_us=to_us(day_bounds(day0, self.home_tz)[0]),
            state=state,
            rng=self._rng(),
            model_params=self.engine.model_params,
            run=self.run,
        )
        ctx._machines = dict(self.engine.machines())
        emissions = self.defn.init_state(ctx, self.run)
        # Seed the full-image caches from the day-0 emissions (latest per PK).
        for name, spec in self._snapshot_specs():
            state.set_table(_cache_name(name), _empty_cache(spec))
        self._upsert_snapshot_cache(state, emissions)
        summary = self._write_day_batch(day0, emissions, state)
        self._write_checkpoint(day0, state)
        self._update_run_manifest(day0, summary)
        return summary

    # -- snapshot images (landing contract: "the four kinds of table") ----------

    def _snapshot_specs(self) -> list[tuple[str, DatasetSpec]]:
        """Implemented ``full_image`` snapshot specs, name-sorted (determinism)."""
        return [
            (name, self.defn.catalog[name])
            for name in sorted(self.defn.catalog)
            if self.defn.catalog[name].status == "implemented"
            and self.defn.catalog[name].load_class is LoadClass.snapshot
            and self.defn.catalog[name].snapshot_mode == "full_image"
        ]

    def _upsert_snapshot_cache(self, state: SimState, emissions: Emissions) -> None:
        """Merge today's emitted rows into each cache (latest emission wins per PK)."""
        for name, spec in self._snapshot_specs():
            records = emissions.get(name, [])
            if not records:
                continue
            cols = _cache_columns(spec)
            incoming = records_to_frame(records, spec).select(cols)
            cache = state.tables.get(_cache_name(name))
            merged = incoming if cache is None else pl.concat([cache, incoming])
            pk = spec.primary_keys()
            state.set_table(
                _cache_name(name),
                merged.unique(subset=pk, keep="last", maintain_order=True).sort(pk),
            )

    def _apply_snapshots(self, state: SimState, day: date, emissions: Emissions) -> None:
        """Update the caches, then on the snapshot weekday deliver the full image."""
        self._upsert_snapshot_cache(state, emissions)
        if not self.run.snapshot_day(day):
            return
        for name, _spec in self._snapshot_specs():
            cache = state.tables.get(_cache_name(name))
            if cache is not None and cache.height:
                # Today's changes are already merged: one row per PK.
                emissions[name] = cache.to_dicts()

    def _ensure_snapshot_caches(self, state: SimState, as_of: date) -> None:
        """Seed any missing cache from ground truth up to ``as_of``.

        Checkpoints written before full-image resends existed carry no cache;
        the delivered ground truth is the only record of what was emitted, so
        reuse ``truth.materialize`` (latest row per PK) and drop the batch
        columns the cache does not hold.
        """
        from common.engine.truth import materialize

        for name, spec in self._snapshot_specs():
            if _cache_name(name) in state.tables:
                continue
            truth = materialize(self, as_of, name)
            cols = _cache_columns(spec)
            schema = _cache_schema(spec)
            frame = truth.select([pl.col(c).cast(schema[c]) for c in cols])
            state.set_table(_cache_name(name), frame.sort(spec.primary_keys()))

    # -- advance ---------------------------------------------------------------

    def advance(
        self,
        through: date,
        on_day: Callable[[DaySummary], None] | None = None,
    ) -> list[DaySummary]:
        """Run every missing day up to ``through``; a no-op if already there.

        ``on_day`` is called after each day's batch (and any checkpoint) is
        written, so long catch-up runs can report progress as they go.
        """
        from common.engine import checkpoint as ckpt

        state_dir = self.storage.local_path("state")
        current = ckpt.current_day(state_dir)
        if current is None:
            raise ckpt.CheckpointError("no state: run `shd init --run …` first")
        ckpt.guard_resume(
            state_dir, config_hash=self.run.config_hash(), catalog_hash=self._catalog_hash
        )
        if through <= current:
            return []

        state = ckpt.read_checkpoint(state_dir, current)
        if self.defn.revive_state is not None:
            self.defn.revive_state(state)
        self._ensure_snapshot_caches(state, current)
        rng = self._rng()
        summaries: list[DaySummary] = []
        day = current
        while day < through:
            day += timedelta(days=1)
            emissions = self.engine.run_day(state, day, rng)
            self._apply_snapshots(state, day, emissions)
            summaries.append(self._write_day_batch(day, emissions, state))
            day_index = (day - self.run.simulation.start_date).days
            due = (
                day_index % self.run.checkpoint.every_days == 0
                or day == through
                or (self.run.checkpoint.retain_month_end and ckpt.month_end(day))
            )
            if due:
                self._write_checkpoint(day, state)
                # Prune as we go: a long catch-up must not pile up a
                # checkpoint per day before the first retention pass
                # (§9.6 checkpoint-size budget; storage observed 19 GB).
                self._apply_retention(day)
            if on_day is not None:
                on_day(summaries[-1])
        # Always persist the final day, whatever every_days says.
        self._write_checkpoint(through, state)
        self._update_run_manifest(through, summaries[-1] if summaries else None)
        self._apply_retention(through)
        return summaries

    def _write_checkpoint(self, day: date, state: SimState) -> None:
        from common.engine import checkpoint as ckpt

        state_dir = self.storage.local_path("state")
        state_dir.mkdir(parents=True, exist_ok=True)
        # Heavy stores round-trip through Parquet tables, not meta.json.
        if self.defn.sync_state is not None:
            self.defn.sync_state(state)
        try:
            ckpt.write_checkpoint(state_dir, day, state, self._base_meta())
        finally:
            if self.defn.revive_state is not None:
                self.defn.revive_state(state)

    def _apply_retention(self, through: date) -> None:
        from common.engine import checkpoint as ckpt

        ckpt.apply_retention(
            self.storage.local_path("state"),
            retain_daily=self.run.checkpoint.retain_daily,
            retain_month_end=self.run.checkpoint.retain_month_end,
            keep_day=through,
        )

    # -- rebuild (idempotency proof) ---------------------------------------------

    def rebuild(self, from_day: date) -> list[DaySummary]:
        """Re-run from ``from_day``; assert identical content hashes."""
        from common.engine import checkpoint as ckpt

        state_dir = self.storage.local_path("state")
        current = ckpt.current_day(state_dir)
        if current is None or from_day > current:
            raise ckpt.CheckpointError(
                f"rebuild --from {from_day} requires a checkpoint history through it"
            )
        prior_day = from_day - timedelta(days=1)
        expected = self._capture_content_hashes(from_day, current)
        state = ckpt.read_checkpoint(state_dir, prior_day)
        if self.defn.revive_state is not None:
            self.defn.revive_state(state)
        self._ensure_snapshot_caches(state, prior_day)
        rng = self._rng()
        summaries: list[DaySummary] = []
        day = prior_day
        while day < current:
            day += timedelta(days=1)
            emissions = self.engine.run_day(state, day, rng)
            self._apply_snapshots(state, day, emissions)
            summaries.append(self._write_day_batch(day, emissions, state))
            self._write_checkpoint(day, state)
        mismatches = self._compare_content_hashes(expected, from_day, current)
        if mismatches:
            raise ckpt.CheckpointError(
                "rebuild produced different content: " + "; ".join(mismatches[:5])
            )
        self._update_run_manifest(current, summaries[-1] if summaries else None)
        return summaries

    def _capture_content_hashes(self, from_day: date, through: date) -> dict[str, str]:
        """Content hashes of already-delivered batches, keyed ``day|dest|entity``."""
        captured: dict[str, str] = {}
        day = from_day - timedelta(days=1)
        while day < through:
            day += timedelta(days=1)
            batch_id = batch_id_for(self.run.prefix, day)
            control_rel = layout.control_record_path(batch_id, 1)
            if self.storage.exists(control_rel):
                control = self.storage.read_json(control_rel)
                for entry in control.get("entities", []):
                    for file_entry in entry.get("files", []):
                        key = f"{day}|landing|{entry['entity']}|{file_entry['format']}"
                        captured[key] = str(file_entry["content_hash"])
            for name, spec in self.defn.catalog.items():
                if spec.status != "implemented":
                    continue
                rel = layout.ground_truth_part(spec.source_system, name, day, batch_id)
                if self.storage.exists(rel):
                    frame = self._read_parquet(rel)
                    key = f"{day}|ground_truth|{name}"
                    captured[key] = content_hash(frame.to_dicts())
            dm_rel = layout.defect_manifest_part(day)
            if self.storage.exists(dm_rel):
                frame = self._read_parquet(dm_rel)
                captured[f"{day}|defects|manifest"] = content_hash(frame.to_dicts())
        return captured

    def _compare_content_hashes(
        self, expected: dict[str, str], from_day: date, through: date
    ) -> list[str]:
        mismatches: list[str] = []
        day = from_day - timedelta(days=1)
        while day < through:
            day += timedelta(days=1)
            batch_id = batch_id_for(self.run.prefix, day)
            control_rel = layout.control_record_path(batch_id, 1)
            if self.storage.exists(control_rel):
                control = self.storage.read_json(control_rel)
                for entry in control.get("entities", []):
                    for file_entry in entry.get("files", []):
                        key = f"{day}|landing|{entry['entity']}|{file_entry['format']}"
                        got = str(file_entry["content_hash"])
                        want = expected.get(key)
                        if want is not None and want != got:
                            mismatches.append(f"{key}: {want[:8]}… != {got[:8]}…")
            for name, spec in self.defn.catalog.items():
                if spec.status != "implemented":
                    continue
                rel = layout.ground_truth_part(spec.source_system, name, day, batch_id)
                key = f"{day}|ground_truth|{name}"
                if key in expected:
                    frame = self._read_parquet(rel)
                    got = content_hash(frame.to_dicts())
                    if expected[key] != got:
                        mismatches.append(f"{key}: {expected[key][:8]}… != {got[:8]}…")
            dm_rel = layout.defect_manifest_part(day)
            key = f"{day}|defects|manifest"
            if self.storage.exists(dm_rel) and key in expected:
                frame = self._read_parquet(dm_rel)
                got = content_hash(frame.to_dicts())
                if expected[key] != got:
                    mismatches.append(f"{key}: {expected[key][:8]}… != {got[:8]}…")
        return mismatches

    def _read_parquet(self, rel: str) -> pl.DataFrame:
        import io

        payload = self.storage.read_bytes(rel)
        return pl.read_parquet(io.BytesIO(payload))

    # -- batch writing ------------------------------------------------------------

    def _write_day_batch(
        self,
        day: date,
        emissions: Emissions,
        state: SimState | None = None,
    ) -> DaySummary:
        batch_id = batch_id_for(self.run.prefix, day)
        extracted_at = extraction_at(day, self.run.cutoff_time, self.home_tz)
        window_start, window_end = day_bounds(day, self.home_tz)
        rng = self._rng()
        defect_state: dict[str, Any] = (
            state.meta.setdefault("defect_state", {}) if state is not None else {}
        )
        pending_redeliver: list[dict[str, Any]] = defect_state.pop(
            f"redeliver::{day.isoformat()}", []
        )

        entity_entries: list[dict[str, Any]] = []
        summary = DaySummary(day=day)
        defect_rows: list[dict[str, Any]] = []
        held_back: dict[str, list[dict[str, Any]]] = {}

        for name in sorted(self.defn.catalog):
            spec = self.defn.catalog[name]
            if spec.status != "implemented":
                continue
            records = emissions.get(name, [])
            if not records:
                continue

            # Ground truth: clean mirror with _delivery_seq = 1 (ADR-007).
            self.writer.write_ground_truth(spec, records, day, batch_id, extracted_at)
            summary.entities[name] = len(records)

            # Landing: clean records, or the defect-injected representation.
            if self.injector is not None:
                defect_rng = rng.keyed("defects", spec.name, day.toordinal())
                delivered, manifest_rows = self.injector.inject(
                    defect_rng,
                    records,
                    spec,
                    batch_id=batch_id,
                    delivery_seq=1,
                    batch_date=day,
                    state=defect_state,
                )
                defect_rows.extend(manifest_rows)
            else:
                delivered = records
            entries = self.writer.write_landing(
                spec,
                delivered,
                day,
                batch_id,
                1,
                extracted_at,
                also_parquet="parquet" in self.run.extract.formats,
            )
            # Schema drift (§5.6.1): post-frame mutation from a scheduled batch.
            drift = self._active_drift(name, day, defect_state)
            if drift is not None:
                frame = self._read_landing_frame(entries[0].path)
                frame = self._apply_drift(frame, drift)
                for entry in entries:
                    payload = self._render_frame(frame, entry.fmt)
                    self.storage.write_bytes(entry.path, payload)
                    from common.contract.hashing import file_sha256

                    entry.sha256 = file_sha256(payload)
            entity_entries.append(self.writer.entity_control_entry(spec, entries))

            # Partial batch failure (§5.6.1): hold one entity back today,
            # redeliver as delivery_seq=2 tomorrow.
            if (
                self.run.defects.partial_batch_rate > 0
                and not held_back
                and rng.keyed("defects.partial", day.toordinal()).random()
                < self.run.defects.partial_batch_rate
            ):
                held_back[name] = delivered
                entity_entries.pop()  # today's control omits the entity
                defect_rows.append(
                    self._batch_defect_row(
                        day,
                        batch_id,
                        "partial_batch_failure",
                        name,
                        details={"missing_entities": [name]},
                    )
                )

        # Redeliveries due today (from a prior partial batch).
        redelivery_entries: list[dict[str, Any]] = []
        for entry_spec in pending_redeliver:
            redeliver_spec = self.defn.catalog.get(entry_spec["entity"])
            if redeliver_spec is None:
                continue
            rows = entry_spec["records"]
            entries = self.writer.write_landing(
                redeliver_spec,
                rows,
                day,
                entry_spec["batch_id"],
                entry_spec["delivery_seq"],
                extracted_at,
                also_parquet="parquet" in self.run.extract.formats,
            )
            redelivery_entries.append(self.writer.entity_control_entry(spec, entries))

        # Latent outputs (ADR-007): emissions keyed "latent/<name>".
        for key, records in emissions.items():
            if key.startswith("latent/"):
                self.writer.write_latent(key[len("latent/") :], records, day, batch_id)

        # Scenario log: which scenarios were active on this day.
        active = self.run.active_scenarios(day)
        if active:
            self._append_scenario_log(day, batch_id, active)

        # Defect manifest is always written, even when empty (§5.6.3).
        self.writer.write_defect_manifest(defect_rows, day)
        summary.defect_rows = len(defect_rows)

        # Replayed batch (§5.6.1): a prior delivery's files re-sent
        # byte-identically under a new batch_date partition.
        status = "complete"
        missing: list[str] = sorted(held_back)
        redelivers: dict[str, Any] | None = None
        if held_back:
            status = "partial"
            tomorrow = day + timedelta(days=1)
            queue = defect_state.setdefault(f"redeliver::{tomorrow.isoformat()}", [])
            for name, rows in held_back.items():
                queue.append(
                    {
                        "entity": name,
                        "records": rows,
                        "batch_id": batch_id,
                        "delivery_seq": 2,
                    }
                )
        elif (
            self.run.defects.replay_rate > 0
            and rng.keyed("defects.replay", day.toordinal()).random() < self.run.defects.replay_rate
        ):
            replayed = self._replay_previous_batch(day, batch_id)
            if replayed is not None:
                status = "replay"
                redelivers = replayed

        # Control record LAST: its presence is the _SUCCESS semantics (§5.4).
        control = build_control_record(
            batch_id=batch_id,
            delivery_seq=1,
            batch_date=day,
            project=self.defn.name,
            window_start=window_start,
            window_end=window_end,
            extracted_at=extracted_at,
            status=status,
            engine_version=ENGINE_VERSION,
            config_hash=self.run.config_hash(),
            catalog_hash=self._catalog_hash,
            seed=self.run.seed,
            entities=entity_entries,
            missing_entities=missing,
            redelivers=redelivers,
        )
        self.writer.write_control(control)

        # Redelivery control record (delivery_seq=2) for prior partials
        # whose files landed today: a separate, complete delivery.
        if redelivery_entries:
            prior_batch_id = pending_redeliver[0]["batch_id"]
            redelivery_control = build_control_record(
                batch_id=prior_batch_id,
                delivery_seq=2,
                batch_date=day,
                project=self.defn.name,
                window_start=window_start,
                window_end=window_end,
                extracted_at=extracted_at,
                status="complete",
                engine_version=ENGINE_VERSION,
                config_hash=self.run.config_hash(),
                catalog_hash=self._catalog_hash,
                seed=self.run.seed,
                entities=redelivery_entries,
                redelivers={"batch_id": prior_batch_id, "delivery_seq": 1},
            )
            self.writer.write_control(redelivery_control)
        return summary

    # -- batch-level defect helpers --------------------------------------------

    def _batch_defect_row(
        self,
        day: date,
        batch_id: str,
        defect_type: str,
        entity: str,
        *,
        details: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "defect_id": f"{batch_id}-d1-999",
            "batch_id": batch_id,
            "delivery_seq": 1,
            "batch_date": day,
            "entity": entity,
            "source_system": self.defn.catalog[entity].source_system
            if entity in self.defn.catalog
            else "",
            "defect_type": defect_type,
            "pk_value": None,
            "column": None,
            "original_value": None,
            "injected_value": None,
            "details": json.dumps(details, sort_keys=True, default=str),
        }

    def _active_drift(
        self, entity: str, day: date, defect_state: dict[str, Any]
    ) -> dict[str, Any] | None:
        for drift in self.run.defects.schema_drift:
            if drift.get("entity") != entity:
                continue
            try:
                from_batch = date.fromisoformat(str(drift.get("from_batch")))
            except ValueError:
                continue
            if day >= from_batch:
                activated = defect_state.setdefault("drift_activated", {})
                activated.setdefault(entity, []).append(drift.get("change"))
                return drift
        return None

    def _apply_drift(self, frame: pl.DataFrame, drift: dict[str, Any]) -> pl.DataFrame:
        change = drift.get("change")
        column = str(drift.get("column", "drift_col"))
        if change == "add_column":
            return frame.with_columns(pl.lit(None, dtype=pl.Utf8).alias(column))
        if change == "rename":
            old = str(drift.get("from_column", column))
            if old in frame.columns:
                return frame.rename({old: column})
            return frame
        if change == "widen":
            if column in frame.columns:
                return frame.with_columns(pl.col(column).cast(pl.Utf8))
            return frame
        return frame

    def _read_landing_frame(self, rel: str) -> pl.DataFrame:
        import io

        payload = self.storage.read_bytes(rel)
        if rel.endswith(".parquet"):
            return pl.read_parquet(io.BytesIO(payload))
        if rel.endswith(".ndjson"):
            return pl.read_ndjson(io.BytesIO(payload))
        return pl.read_csv(io.BytesIO(payload))

    def _render_frame(self, frame: pl.DataFrame, fmt: str) -> bytes:
        from common.exporters.batch_writer import _render_native

        return _render_native(frame, fmt)

    def _replay_previous_batch(self, day: date, batch_id: str) -> dict[str, Any] | None:
        previous = day - timedelta(days=1)
        prev_id = batch_id_for(self.run.prefix, previous)
        prev_control_rel = layout.control_record_path(prev_id, 1)
        if not self.storage.exists(prev_control_rel):
            return None
        prev_control = self.storage.read_json(prev_control_rel)
        copied: list[dict[str, Any]] = []
        for entry in prev_control.get("entities", []):
            for file_entry in entry.get("files", []):
                payload = self.storage.read_bytes(file_entry["path"])
                new_path = file_entry["path"].replace(
                    f"batch_date={previous.isoformat()}", f"batch_date={day.isoformat()}"
                )
                self.storage.write_bytes(new_path, payload)
                copied.append({"path": new_path, "sha256": file_entry["sha256"]})
        if not copied:
            return None
        return {"batch_id": prev_id, "entities": copied}

    def _append_scenario_log(self, day: date, batch_id: str, active: list[Any]) -> None:
        rel = layout.scenario_log_path()
        rows = [
            {
                "batch_id": batch_id,
                "day": day,
                "scenario_name": s.name,
                "kind": s.kind,
                "magnitude": s.magnitude,
                "targets": json.dumps(s.targets, sort_keys=True),
            }
            for s in active
        ]
        new_frame = pl.DataFrame(
            rows,
            schema={
                "batch_id": pl.Utf8,
                "day": pl.Date,
                "scenario_name": pl.Utf8,
                "kind": pl.Utf8,
                "magnitude": pl.Float64,
                "targets": pl.Utf8,
            },
        )
        if self.storage.exists(rel):
            existing = self._read_parquet(rel)
            new_frame = pl.concat([existing, new_frame])
        import io

        buf = io.BytesIO()
        new_frame.write_parquet(buf)
        self.storage.write_bytes(rel, buf.getvalue())

    # -- run manifest (§5.5) ---------------------------------------------------------

    def _update_run_manifest(self, through_day: date, summary: DaySummary | None) -> None:
        rel = layout.run_manifest_path()
        manifest: dict[str, Any] = {}
        if self.storage.exists(rel):
            manifest = self.storage.read_json(rel)
        # setdefault, not get: with ``get`` the entity registry accumulates
        # in a detached dict whenever the key is absent and is silently
        # dropped from the written manifest (status showed last_batch None).
        entities = manifest.setdefault("entities", {})
        for name, spec in self.defn.catalog.items():
            entry = entities.setdefault(
                name,
                {
                    "schema": [[f.name, f.dtype] for f in spec.fields],
                    "landing_rows": 0,
                    "ground_truth_rows": 0,
                    "last_batch": None,
                },
            )
            if summary is not None and name in summary.entities:
                rows = summary.entities[name]
                entry["landing_rows"] += rows
                entry["ground_truth_rows"] += rows
                entry["last_batch"] = batch_id_for(self.run.prefix, summary.day)
        manifest.update(
            {
                "project": self.defn.name,
                "seed": self.run.seed,
                "config_hash": self.run.config_hash(),
                "catalog_hash": self._catalog_hash,
                "engine_version": ENGINE_VERSION,
                "start_date": self.run.simulation.start_date.isoformat(),
                "through_day": through_day.isoformat(),
                "source_versions": manifest.get("source_versions", {}),
                "validation": manifest.get("validation", {}),
                "generated_at": _now_iso(),
            }
        )
        self.storage.write_text(rel, json.dumps(manifest, sort_keys=True, indent=2))

    # -- status ---------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        from common.engine import checkpoint as ckpt

        state_dir = self.storage.local_path("state")
        current = ckpt.current_day(state_dir) if state_dir.exists() else None
        rng_note = "fresh RNGManager per process; keyed streams need no state"
        counters: dict[str, int] = {}
        if current is not None:
            try:
                state = ckpt.read_checkpoint(state_dir, current)
                if self.defn.revive_state is not None:
                    self.defn.revive_state(state)
                counters = dict(state.counters)
            except ckpt.CheckpointError:
                counters = {}
        rel = layout.run_manifest_path()
        manifest = self.storage.read_json(rel) if self.storage.exists(rel) else {}
        return {
            "project": self.defn.name,
            "through_day": current.isoformat() if current else None,
            "start_date": self.run.simulation.start_date.isoformat(),
            "last_batch": (
                manifest.get("entities", {})
                and max(
                    (e.get("last_batch") or "" for e in manifest.get("entities", {}).values()),
                    default="",
                )
            )
            or None,
            "counters": counters,
            "pending_deferrals": 0,
            "defects_enabled": self.run.defects.enabled,
            "rng": rng_note,
        }


def _now_iso() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()
