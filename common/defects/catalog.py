"""The full defect catalog (PLAN §5.6.1, ADR-012): stateless + deferral types.

Stateless types mutate records in place. Deferral types (``delayed_event``,
``late_arriving``, ``out_of_order``) move a row to a later batch via the
persisted ``defect_state`` queue; the manifest row is built at release time
with the release batch's identity and ``details`` carrying
``due_batch_id``/``delivered_batch_id`` (§5.6.1). Batch-level types
(``schema_drift``, ``partial_batch_failure``, ``replayed_batch``) are driven
by the runner (control records), not per-entity.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np

from common.contract.columns import with_contract_columns
from common.schemas.dataset import DatasetSpec

from .injector import BatchDefectInjector, _serialize

#: every per-entity type the catalog injector knows.
CATALOG_TYPES = (
    "duplicate",
    "missing",
    "inconsistent_category",
    "inconsistent_date_format",
    "delayed_event",
    "out_of_order",
    "late_arriving",
    "id_mismatch",
    "retroactive_correction",
    "historical_attribute_change",
)


def _as_date(record: dict[str, Any]) -> date:
    for name in ("source_updated_at", "recorded_at", "occurred_at"):
        value = record.get(name)
        if isinstance(value, datetime):
            return value.astimezone(UTC).date()
    from datetime import UTC as _UTC

    return datetime.now(_UTC).date()


class CatalogDefectInjector(BatchDefectInjector):
    """All per-entity §5.6.1 types over one clean entity batch."""

    known_types = CATALOG_TYPES

    def __init__(
        self,
        rates: dict[str, float],
        *,
        variant_maps: dict[str, dict[str, list[str]]] | None = None,
        delayed_min_hours: float = 2.0,
        delayed_max_hours: float = 72.0,
        late_min_days: int = 1,
        late_max_days: int = 7,
        out_of_order_defer_days: int = 1,
        id_variant_rate: float = 0.5,
    ) -> None:
        unknown = set(rates) - set(CATALOG_TYPES)
        if unknown:
            raise ValueError(f"unknown defect rate key(s): {sorted(unknown)}")
        super().__init__(rates)
        self.variant_maps = variant_maps or {}
        self.delayed_min_hours = delayed_min_hours
        self.delayed_max_hours = delayed_max_hours
        self.late_min_days = late_min_days
        self.late_max_days = late_max_days
        self.out_of_order_defer_days = out_of_order_defer_days
        self.id_variant_rate = id_variant_rate

    # -- entry point ---------------------------------------------------------

    def inject(
        self,
        rng: np.random.Generator,
        records: list[dict[str, Any]],
        spec: DatasetSpec,
        *,
        batch_id: str,
        delivery_seq: int,
        batch_date: Any,
        state: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Return ``(delivered records, manifest rows)`` for one entity batch.

        ``state`` is the persisted ``defect_state`` dict; deferred rows
        scheduled for today's batch date are released into the delivery.
        """
        state = state if state is not None else {}
        manifest: list[dict[str, Any]] = []

        def emit_row(
            defect_type: str,
            pk_value: Any,
            *,
            column: str | None = None,
            original_value: Any = None,
            injected_value: Any = None,
            details: dict[str, Any] | None = None,
        ) -> None:
            self._row(
                manifest,
                batch_id=batch_id,
                delivery_seq=delivery_seq,
                batch_date=batch_date,
                spec=spec,
                defect_type=defect_type,
                pk_value=pk_value,
                n=len(manifest) + 1,
                column=column,
                original_value=original_value,
                injected_value=injected_value,
                details=details,
            )

        delivered = self._apply_stateless(rng, records, spec, emit_row)
        delivered = self._apply_deferrals(rng, delivered, spec, emit_row, state, batch_date)
        # Release deferred rows scheduled for this batch date. Deferred
        # entries round-trip through JSON: restore typed values first.
        released = state.pop(f"deferred::{spec.name}::{_iso(batch_date)}", [])
        for entry in released:
            record = _restore_types(entry["record"], spec)
            delivered.append(record)
            emit_row(
                entry["defect_type"],
                entry["pk_value"],
                column=entry.get("column"),
                original_value=_restore_value(entry.get("original_value")),
                injected_value=_restore_value(entry.get("injected_value")),
                details=entry.get("details"),
            )
        return delivered, manifest

    # -- stateless types ------------------------------------------------------

    def _apply_stateless(
        self,
        rng: np.random.Generator,
        records: list[dict[str, Any]],
        spec: DatasetSpec,
        emit_row: Any,
    ) -> list[dict[str, Any]]:
        delivered = [dict(r) for r in records]
        pk_cols = spec.primary_keys()
        pk = pk_cols[0] if pk_cols else None

        if self.rates.get("duplicate", 0.0) > 0:
            delivered = self._duplicate_with(rng, delivered, emit_row, spec)
        if self.rates.get("missing", 0.0) > 0:
            delivered = self._missing_with(rng, delivered, emit_row, spec)
        delivered = self._inconsistent_category(rng, delivered, spec, emit_row, pk)
        delivered = self._inconsistent_date_format(rng, delivered, spec, emit_row, pk)
        delivered = self._id_mismatch(rng, delivered, spec, emit_row, pk)
        delivered = self._retroactive_correction(rng, delivered, spec, emit_row, pk)
        delivered = self._historical_attribute_change(rng, delivered, spec, emit_row, pk)
        return delivered

    def _missing_with(
        self,
        rng: np.random.Generator,
        records: list[dict[str, Any]],
        emit_row: Any,
        spec: DatasetSpec,
    ) -> list[dict[str, Any]]:
        rate = self.rates.get("missing", 0.0)
        if not records or rate <= 0:
            return records
        pk_cols = spec.primary_keys()
        full = with_contract_columns(spec)
        eligible = [
            f.name
            for f in full.fields
            if f.defect_eligible
            and f.name not in pk_cols
            and f.name not in ("_batch_id", "_delivery_seq", "_extracted_at")
        ]
        if not eligible:
            return records
        for record in records:
            if rng.random() >= rate:
                continue
            column = str(rng.choice(eligible))
            original = record.get(column)
            record[column] = None
            emit_row(
                "missing",
                record.get(pk_cols[0]) if pk_cols else None,
                column=column,
                original_value=original,
                injected_value=None,
            )
        return records

    def _duplicate_with(
        self,
        rng: np.random.Generator,
        records: list[dict[str, Any]],
        emit_row: Any,
        spec: DatasetSpec,
    ) -> list[dict[str, Any]]:
        rate = self.rates.get("duplicate", 0.0)
        out = list(records)
        if not out or rate <= 0:
            return out
        n = int(rng.binomial(len(out), rate))
        pk = spec.primary_keys()
        for _ in range(n):
            idx = int(rng.integers(len(out)))
            source = out[idx]
            copy = dict(source)
            out.append(copy)
            emit_row(
                "duplicate",
                copy.get(pk[0]) if pk else None,
                details={"duplicate_of_pk": _serialize(source.get(pk[0]) if pk else None)},
            )
        return out

    def _inconsistent_category(
        self,
        rng: np.random.Generator,
        records: list[dict[str, Any]],
        spec: DatasetSpec,
        emit_row: Any,
        pk: str | None,
    ) -> list[dict[str, Any]]:
        rate = self.rates.get("inconsistent_category", 0.0)
        if rate <= 0 or not self.variant_maps:
            return records
        pk_cols = spec.primary_keys()
        for record in records:
            if rng.random() >= rate:
                continue
            eligible = [
                (column, record[column])
                for column, variants in self.variant_maps.items()
                if column in record and column not in pk_cols and record[column] in variants
            ]
            if not eligible:
                continue
            column, original = eligible[int(rng.integers(len(eligible)))]
            variants = self.variant_maps[column][original]
            injected = str(variants[int(rng.integers(len(variants)))])
            record[column] = injected
            emit_row(
                "inconsistent_category",
                record.get(pk),
                column=column,
                original_value=original,
                injected_value=injected,
            )
        return records

    def _inconsistent_date_format(
        self,
        rng: np.random.Generator,
        records: list[dict[str, Any]],
        spec: DatasetSpec,
        emit_row: Any,
        pk: str | None,
    ) -> list[dict[str, Any]]:
        rate = self.rates.get("inconsistent_date_format", 0.0)
        if rate <= 0 or spec.native_format != "csv":
            return records
        for record in records:
            if rng.random() >= rate:
                continue
            dt_columns = [
                f.name for f in spec.fields if f.dtype == "DatetimeUTC" and f.defect_eligible
            ]
            if not dt_columns:
                continue
            column = str(rng.choice(dt_columns))
            value = record.get(column)
            if not isinstance(value, datetime):
                continue
            style = int(rng.integers(0, 2))
            injected = (
                value.strftime("%m/%d/%Y %H:%M") if style == 0 else value.strftime("%Y%m%d%H%M")
            )
            record[column] = injected
            emit_row(
                "inconsistent_date_format",
                record.get(pk),
                column=column,
                original_value=value,
                injected_value=injected,
                details={"injected_format": "MM/DD/YYYY HH:MM" if style == 0 else "YYYYMMDDHHMM"},
            )
        return records

    def _id_mismatch(
        self,
        rng: np.random.Generator,
        records: list[dict[str, Any]],
        spec: DatasetSpec,
        emit_row: Any,
        pk: str | None,
    ) -> list[dict[str, Any]]:
        rate = self.rates.get("id_mismatch", 0.0)
        if rate <= 0:
            return records
        pk_cols = spec.primary_keys()
        fk_cols = [f.name for f in spec.fields if f.foreign_key and f.name not in pk_cols]
        candidates = fk_cols + ([pk] if pk else [])
        if not candidates:
            return records
        for record in records:
            if rng.random() >= rate:
                continue
            column = str(rng.choice(candidates))
            original = record.get(column)
            if not isinstance(original, str) or "_" not in original:
                continue
            prefix, _, number = original.rpartition("_")
            if rng.random() < self.id_variant_rate:
                injected = f"{prefix.lower()}-{int(number)}"
            else:
                injected = f"PA{int(number):07d}"  # leading zeros stripped
            record[column] = injected
            emit_row(
                "id_mismatch",
                record.get(pk),
                column=column,
                original_value=original,
                injected_value=injected,
            )
        return records

    def _retroactive_correction(
        self,
        rng: np.random.Generator,
        records: list[dict[str, Any]],
        spec: DatasetSpec,
        emit_row: Any,
        pk: str | None,
    ) -> list[dict[str, Any]]:
        rate = self.rates.get("retroactive_correction", 0.0)
        if rate <= 0:
            return records
        pk_cols = spec.primary_keys()
        correctable = [
            f.name
            for f in spec.fields
            if f.defect_eligible
            and f.dtype in ("Float64", "Int64", "Int32")
            and f.name not in pk_cols
        ]
        if not correctable:
            return records
        for record in records:
            if rng.random() >= rate:
                continue
            column = str(rng.choice(correctable))
            original = record.get(column)
            if original is None:
                continue
            wrong = (
                round(float(original) * 1.08, 2)
                if isinstance(original, (float, int)) and not isinstance(original, bool)
                else original
            )
            if wrong == original:
                wrong = float(original) + 1.0
            record[column] = wrong
            emit_row(
                "retroactive_correction",
                record.get(pk),
                column=column,
                original_value=original,
                injected_value=wrong,
                details={
                    "wrong_value": _serialize(wrong),
                    "corrected_in_batch": "later",
                },
            )
        return records

    def _historical_attribute_change(
        self,
        rng: np.random.Generator,
        records: list[dict[str, Any]],
        spec: DatasetSpec,
        emit_row: Any,
        pk: str | None,
    ) -> list[dict[str, Any]]:
        rate = self.rates.get("historical_attribute_change", 0.0)
        if rate <= 0 or spec.load_class.value != "snapshot":
            return records
        pk_cols = spec.primary_keys()
        for record in records:
            if rng.random() >= rate:
                continue
            column = str(
                rng.choice(
                    [
                        f.name
                        for f in spec.fields
                        if f.dtype in ("Utf8", "String")
                        and f.defect_eligible
                        and f.name not in pk_cols
                    ]
                    or ["name"]
                )
            )
            original = record.get(column)
            if original is None:
                continue
            injected = f"{original} (re-issued)"
            record[column] = injected
            emit_row(
                "historical_attribute_change",
                record.get(pk),
                column=column,
                original_value=original,
                injected_value=injected,
                details={"effective_from": (_as_date(record) - timedelta(days=30)).isoformat()},
            )
        return records

    # -- deferral types ---------------------------------------------------------

    def _apply_deferrals(
        self,
        rng: np.random.Generator,
        records: list[dict[str, Any]],
        spec: DatasetSpec,
        emit_row: Any,
        state: dict[str, Any],
        batch_date: Any,
    ) -> list[dict[str, Any]]:
        pk_cols = spec.primary_keys()
        pk = pk_cols[0] if pk_cols else None
        delivered: list[dict[str, Any]] = []

        late_rate = self.rates.get("late_arriving", 0.0)
        delayed_rate = self.rates.get("delayed_event", 0.0)
        ooo_rate = self.rates.get("out_of_order", 0.0)

        for record in records:
            roll = rng.random()
            if late_rate > 0 and roll < late_rate:
                k = int(rng.integers(self.late_min_days, self.late_max_days + 1))
                bucket = (_iso(batch_date) and None) or None
                bucket = (_as_date(record) + timedelta(days=k)).isoformat()
                state.setdefault(f"deferred::{spec.name}::{bucket}", []).append(
                    {
                        "record": record,
                        "defect_type": "late_arriving",
                        "pk_value": record.get(pk),
                        "details": {
                            "due_batch_id": _due_batch(record),
                            "delivered_lag_days": k,
                        },
                    }
                )
                continue
            if delayed_rate > 0 and late_rate <= roll < late_rate + delayed_rate:
                delay_hours = float(rng.uniform(self.delayed_min_hours, self.delayed_max_hours))
                original = record.get("recorded_at")
                if isinstance(original, datetime):
                    shifted = original + timedelta(hours=delay_hours)
                    record["recorded_at"] = shifted
                    bucket = shifted.astimezone(UTC).date().isoformat()
                    state.setdefault(f"deferred::{spec.name}::{bucket}", []).append(
                        {
                            "record": record,
                            "defect_type": "delayed_event",
                            "pk_value": record.get(pk),
                            "column": "recorded_at",
                            "original_value": original,
                            "injected_value": shifted,
                            "details": {"delay_hours": round(delay_hours, 3)},
                        }
                    )
                    continue
            if (
                ooo_rate > 0
                and late_rate + delayed_rate <= roll < late_rate + delayed_rate + ooo_rate
            ):
                # Cross-batch inversion: the earlier row is deferred so a
                # later lifecycle row of the same entity ships first.
                bucket = (
                    _as_date(record) + timedelta(days=self.out_of_order_defer_days)
                ).isoformat()
                state.setdefault(f"deferred::{spec.name}::{bucket}", []).append(
                    {
                        "record": record,
                        "defect_type": "out_of_order",
                        "pk_value": record.get(pk),
                        "details": {"inverted_with_pk": record.get(pk)},
                    }
                )
                continue
            delivered.append(record)
        return delivered


def _iso(batch_date: Any) -> str:
    return batch_date.isoformat() if isinstance(batch_date, date) else str(batch_date)


def _restore_value(value: Any) -> Any:
    """Best-effort restore of a datetime serialized through JSON."""
    if isinstance(value, str) and len(value) >= 19 and value[10] in "T ":
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return value
    return value


def _restore_types(record: dict[str, Any], spec: DatasetSpec) -> dict[str, Any]:
    """Restore ISO strings back to datetimes for the spec's UTC fields."""
    out = dict(record)
    for field in spec.fields:
        if field.dtype != "DatetimeUTC":
            continue
        value = out.get(field.name)
        if isinstance(value, str):
            out[field.name] = _restore_value(value)
    return out


def _due_batch(record: dict[str, Any]) -> str:
    from common.contract.batch import batch_id_for

    return batch_id_for("X", _as_date(record))
