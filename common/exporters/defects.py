from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import numpy as np

from common.exporters.frames import serialize_value as _serialize_value


class DefectInjector:
    """Injects controlled imperfections into source records after ground truth.

    Operates on lists of record dicts and returns ``(defective records, manifest)``.

    Before any defect is applied, every record is stamped with a stable ``_row_id``
    (its position in the input order). Each manifest row records that stable key
    rather than a list index, so the manifest remains an exact description of the
    final output even after ``out_of_order`` reorders the rows. The ``_row_id`` is
    stripped from the returned records, so the defective output has the same schema
    as the clean ground truth.

    Manifest rows always carry the fixed CO-2 schema (see
    ``common.exporters.frames.DEFECT_MANIFEST_SCHEMA``): type-specific fields are
    serialized into the ``details`` JSON column instead of appearing as ad-hoc
    columns, so empty and populated manifests have identical columns and types.
    """

    def __init__(
        self,
        rng: np.random.Generator,
        rates: dict[str, float],
        late_arrival_min_hours: float = 24.0,
        late_arrival_max_hours: float = 168.0,
    ) -> None:
        self.rng = rng
        self.rates = rates
        self.late_arrival_min_hours = late_arrival_min_hours
        self.late_arrival_max_hours = late_arrival_max_hours

    def inject(
        self, records: list[dict], entity: str, columns: list[str] | None = None
    ) -> tuple[list[dict], list[dict]]:
        manifest: list[dict] = []
        records = [dict(r) for r in records]
        for i, rec in enumerate(records):
            rec["_row_id"] = i
        next_id = len(records)

        records, next_id = self._duplicate(records, entity, next_id, manifest)
        records = self._missing(records, entity, columns, manifest)
        records = self._out_of_order(records, entity, manifest)
        records = self._late_arrival(records, entity, manifest)

        for rec in records:
            rec.pop("_row_id", None)
        return records, manifest

    @staticmethod
    def _serialize(value: object) -> str | None:
        """Canonical string form for manifest value columns (type-stable)."""
        return _serialize_value(value)

    @staticmethod
    def _details(extra: dict) -> str | None:
        """Canonical JSON for type-specific manifest fields."""
        if not extra:
            return None
        return json.dumps(extra, sort_keys=True, default=_serialize_value)

    @classmethod
    def _record(
        cls,
        manifest: list[dict],
        entity: str,
        defect_type: str,
        row_key: int,
        column: str | None = None,
        original_value: object = None,
        injected_value: object = None,
        **extra: object,
    ) -> None:
        manifest.append(
            {
                # Zero-padded so lexicographic order == application order.
                "defect_id": f"{len(manifest) + 1:06d}",
                "entity": entity,
                "defect_type": defect_type,
                "row_key": row_key,
                "column": column,
                "original_value": cls._serialize(original_value),
                "injected_value": cls._serialize(injected_value),
                "details": cls._details(extra),
            }
        )

    def _duplicate(self, records, entity, next_id, manifest) -> tuple[list[dict], int]:
        rate = self.rates.get("duplicate", 0.0)
        if not records or rate <= 0:
            return records, next_id
        n = int(self.rng.binomial(len(records), rate))
        for _ in range(n):
            idx = int(self.rng.integers(len(records)))
            source = records[idx]
            copy = dict(source)
            copy["_row_id"] = next_id
            records.append(copy)
            self._record(
                manifest,
                entity,
                "duplicate",
                next_id,
                duplicate_of=source["_row_id"],
            )
            next_id += 1
        return records, next_id

    def _missing(self, records, entity, columns, manifest) -> list[dict]:
        rate = self.rates.get("missing", 0.0)
        if not records or rate <= 0 or not columns:
            return records
        for rec in records:
            if self.rng.random() < rate:
                column = str(self.rng.choice(columns))
                original = rec.get(column)
                rec[column] = None
                self._record(
                    manifest,
                    entity,
                    "missing",
                    rec["_row_id"],
                    column=column,
                    original_value=original,
                    injected_value=None,
                )
        return records

    def _out_of_order(self, records, entity, manifest) -> list[dict]:
        rate = self.rates.get("out_of_order", 0.0)
        if len(records) < 2 or rate <= 0:
            return records
        n = int(self.rng.binomial(len(records) - 1, rate))
        for _ in range(n):
            idx = int(self.rng.integers(len(records) - 1))
            left, right = records[idx], records[idx + 1]
            records[idx], records[idx + 1] = right, left
            self._record(
                manifest,
                entity,
                "out_of_order",
                left["_row_id"],
                swapped_with=right["_row_id"],
                source_position=idx,
                target_position=idx + 1,
            )
        return records

    def _late_arrival(self, records, entity, manifest) -> list[dict]:
        rate = self.rates.get("late_arrival", 0.0)
        if not records or rate <= 0:
            return records
        for rec in records:
            if self.rng.random() < rate:
                column = "recorded_at" if "recorded_at" in rec else "occurred_at"
                original = rec.get(column)
                if isinstance(original, (datetime, date)):
                    delay = self.rng.uniform(
                        self.late_arrival_min_hours, self.late_arrival_max_hours
                    )
                    shifted = self._shift(original, delay)
                    rec[column] = shifted
                    self._record(
                        manifest,
                        entity,
                        "late_arrival",
                        rec["_row_id"],
                        column=column,
                        original_value=original,
                        injected_value=shifted,
                        delay_hours=delay,
                    )
        return records

    @staticmethod
    def _shift(value: datetime | date, delay_hours: float) -> datetime | date:
        if isinstance(value, datetime):
            return value + timedelta(hours=delay_hours)
        return value + timedelta(days=max(1, round(delay_hours / 24.0)))
