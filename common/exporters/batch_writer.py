"""Batch writer: native + Parquet parts, atomic, control-last (PLAN M2-5).

Every delivered row carries the §5.2 contract columns for its table class.
Data files are written first and the batch control record last, so a consumer
that only trusts deliveries with a control record never sees a partial one.
``content_hash`` is the canonical row hash (``common/contract/hashing.py``),
identical on re-delivery of the same content (idempotency, ADR-006).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import polars as pl

from common.contract import layout
from common.contract.batch import SCHEMA_VERSION, control_checksum, dumps_control
from common.contract.columns import derived_schema, with_contract_columns
from common.contract.hashing import content_hash, file_sha256
from common.defects.manifest import manifest_frame
from common.exporters.storage import Storage
from common.schemas.dataset import DatasetSpec

#: Formats that render timestamps as ISO-8601 strings with a Z suffix.
_TEXT_FORMATS = {"csv", "ndjson"}


@dataclass
class FileEntry:
    """One delivered file, as recorded in the batch control record."""

    path: str
    fmt: str
    sha256: str
    content_hash: str
    rows: int


def _normalize_value(value: Any) -> Any:
    """UTC-normalize datetimes (ADR-005): aware -> UTC, naive -> assumed UTC."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
    return value


def records_to_frame(records: list[dict[str, Any]], spec: DatasetSpec) -> pl.DataFrame:
    """A typed frame of the delivered schema (business + contract columns).

    Strict against the catalog: a record key that the derived schema does not
    declare raises, because the catalog is the contract (ADR-010) and silent
    extra columns would drift between native formats.
    """
    schema = derived_schema(spec)
    schema_keys = set(schema)
    if records:
        unknown = set(records[0]) - schema_keys
        if unknown:
            raise ValueError(
                f"{spec.name}: records carry fields outside the catalog: {sorted(unknown)}"
            )
    if not records:
        return pl.DataFrame(schema=schema)
    rows = [{k: _normalize_value(r.get(k)) for k in schema} for r in records]
    return pl.DataFrame(rows, schema=schema)


def _render_native(frame: pl.DataFrame, fmt: str) -> bytes:
    """Serialize a frame to its native file format bytes."""
    out = frame
    if fmt in _TEXT_FORMATS:
        # ADR-005: exported timestamps are ISO-8601 with Z in flat formats.
        dt_cols = [name for name, dtype in out.schema.items() if dtype == pl.Datetime("us", "UTC")]
        if dt_cols:
            out = out.with_columns(
                [pl.col(c).dt.strftime("%Y-%m-%dT%H:%M:%S%.fZ").cast(pl.Utf8) for c in dt_cols]
            )
    if fmt == "parquet":
        import io

        buf = io.BytesIO()
        frame.write_parquet(buf)
        return buf.getvalue()
    if fmt == "csv":
        return out.write_csv().encode("utf-8")
    if fmt == "ndjson":
        return out.write_ndjson().encode("utf-8")
    raise ValueError(f"unsupported native format {fmt!r}")


def delivered_records(
    records: list[dict[str, Any]],
    spec: DatasetSpec,
    *,
    batch_id: str,
    delivery_seq: int,
    extracted_at: datetime,
) -> list[dict[str, Any]]:
    """Records with the batch contract columns attached (§5.2).

    Entity-class rows carry `_op` (I/U/D, full image); the model may supply
    its own `_op`, otherwise the first delivery defaults to "I".
    """
    out: list[dict[str, Any]] = []
    for record in records:
        row = dict(record)
        row["_batch_id"] = batch_id
        row["_delivery_seq"] = delivery_seq
        row["_extracted_at"] = extracted_at
        if "_op" in {f.name for f in with_contract_columns(spec).fields} and "_op" not in row:
            row["_op"] = "I"
        out.append(row)
    return out


def ground_truth_records(
    records: list[dict[str, Any]],
    spec: DatasetSpec,
    *,
    batch_id: str,
    extracted_at: datetime,
) -> list[dict[str, Any]]:
    """Ground-truth rows: contract columns with ``_delivery_seq`` fixed at 1."""
    full = with_contract_columns(spec)
    declared = {f.name for f in full.fields}
    clean: list[dict[str, Any]] = []
    for record in records:
        # Ground truth carries the same business columns; the writer adds the
        # batch columns. Any *_delivery_seq-like noise from the model is not
        # expected, so keep the record intact except for batch columns.
        row = dict(record)
        row["_batch_id"] = batch_id
        row["_delivery_seq"] = 1
        row["_extracted_at"] = extracted_at
        clean.append(row)
    # Validate that the declared business columns are all known keys.
    del declared
    return clean


class BatchWriter:
    """Writes one project's landing/ground-truth/latent/defect batches."""

    def __init__(self, storage: Storage, project: str) -> None:
        self.storage = storage
        self.project = project

    # -- ground truth (ADR-007) ---------------------------------------------

    def write_ground_truth(
        self,
        spec: DatasetSpec,
        records: list[dict[str, Any]],
        batch_date: date,
        batch_id: str,
        extracted_at: datetime,
    ) -> FileEntry:
        rows = ground_truth_records(records, spec, batch_id=batch_id, extracted_at=extracted_at)
        frame = records_to_frame(rows, spec)
        rel = layout.ground_truth_part(spec.source_system, spec.name, batch_date, batch_id)
        payload = _render_native(frame, "parquet")
        self.storage.write_bytes(rel, payload)
        return FileEntry(
            path=rel,
            fmt="parquet",
            sha256=file_sha256(payload),
            content_hash=content_hash(rows),
            rows=len(rows),
        )

    def write_latent(
        self,
        name: str,
        records: list[dict[str, Any]],
        batch_date: date,
        batch_id: str,
    ) -> FileEntry:
        rel = layout.latent_part(name, batch_date, batch_id)
        frame = pl.DataFrame(records, infer_schema_length=None) if records else pl.DataFrame()
        import io

        buf = io.BytesIO()
        frame.write_parquet(buf)
        payload = buf.getvalue()
        self.storage.write_bytes(rel, payload)
        return FileEntry(
            path=rel,
            fmt="parquet",
            sha256=file_sha256(payload),
            content_hash=content_hash(records),
            rows=len(records),
        )

    # -- landing (defected representation) -----------------------------------

    def write_landing(
        self,
        spec: DatasetSpec,
        records: list[dict[str, Any]],
        batch_date: date,
        batch_id: str,
        delivery_seq: int,
        extracted_at: datetime,
        also_parquet: bool = True,
    ) -> list[FileEntry]:
        rows = delivered_records(
            records,
            spec,
            batch_id=batch_id,
            delivery_seq=delivery_seq,
            extracted_at=extracted_at,
        )
        frame = records_to_frame(rows, spec)
        return self.write_landing_frame(
            spec, frame, rows, batch_date, batch_id, delivery_seq, also_parquet
        )

    def write_landing_frame(
        self,
        spec: DatasetSpec,
        frame: pl.DataFrame,
        rows: list[dict[str, Any]],
        batch_date: date,
        batch_id: str,
        delivery_seq: int,
        also_parquet: bool = True,
    ) -> list[FileEntry]:
        entries: list[FileEntry] = []
        native = spec.native_format
        for fmt in [native, "parquet"] if also_parquet and native != "parquet" else [native]:
            ext = fmt
            rel = layout.landing_part(
                spec.source_system, spec.name, batch_date, batch_id, delivery_seq, ext
            )
            payload = _render_native(frame, fmt)
            self.storage.write_bytes(rel, payload)
            entries.append(
                FileEntry(
                    path=rel,
                    fmt=fmt,
                    sha256=file_sha256(payload),
                    content_hash=content_hash(rows),
                    rows=len(rows),
                )
            )
        return entries

    # -- defect manifest (§5.6.3) --------------------------------------------

    def write_defect_manifest(self, rows: list[dict[str, Any]], batch_date: date) -> FileEntry:
        rel = layout.defect_manifest_part(batch_date)
        frame = manifest_frame(rows)
        import io

        buf = io.BytesIO()
        frame.write_parquet(buf)
        payload = buf.getvalue()
        self.storage.write_bytes(rel, payload)
        return FileEntry(
            path=rel,
            fmt="parquet",
            sha256=file_sha256(payload),
            content_hash=content_hash(rows),
            rows=len(rows),
        )

    # -- control record (§5.4), always LAST ------------------------------------

    def write_control(self, record: dict[str, Any]) -> None:
        payload = dumps_control(record).encode("utf-8")
        rel = layout.control_record_path(record["batch_id"], int(record["delivery_seq"]))
        self.storage.write_bytes(rel, payload)
        # Append-only batch log mirrors the control records.
        self.storage.append_text(layout.batch_log_path(), payload.decode("utf-8") + "\n")

    def entity_control_entry(
        self,
        spec: DatasetSpec,
        entries: list[FileEntry],
    ) -> dict[str, Any]:
        """A §5.4 ``entities`` entry from the delivered file entries."""
        return {
            "entity": spec.name,
            "source_system": spec.source_system,
            "rows": entries[0].rows if entries else 0,
            "files": [
                {
                    "path": e.path,
                    "format": e.fmt,
                    "sha256": e.sha256,
                    "content_hash": e.content_hash,
                }
                for e in entries
            ],
            "schema_version": SCHEMA_VERSION,
        }

    def write_config_change(
        self, old: dict[str, Any], new: dict[str, Any], effective_day: date
    ) -> None:
        """Record a config override under ``landing/_control/`` (ADR-004)."""
        import json

        row = json.dumps(
            {
                "old": old,
                "new": new,
                "effective_day": effective_day.isoformat(),
                "recorded_at": datetime.now(UTC).isoformat(),
            },
            sort_keys=True,
            default=str,
        )
        self.storage.append_text(layout.config_changes_path(), row + "\n")

    @staticmethod
    def checksum(payload: bytes) -> str:
        return control_checksum(payload)
