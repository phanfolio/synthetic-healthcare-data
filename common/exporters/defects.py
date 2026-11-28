from __future__ import annotations

import numpy as np


class DefectInjector:
    """Injects controlled imperfections into source records after ground truth.

    Operates on lists of record dicts and returns (defective records, manifest).
    Each manifest row records the entity, defect type, source index, and column
    so downstream transformations can be objectively validated against the
    clean ground truth.
    """

    def __init__(self, rng: np.random.Generator, rates: dict[str, float]) -> None:
        self.rng = rng
        self.rates = rates

    def inject(
        self, records: list[dict], entity: str, columns: list[str] | None = None
    ) -> tuple[list[dict], list[dict]]:
        manifest: list[dict] = []
        records = [dict(r) for r in records]
        records = self._duplicate(records, entity, manifest)
        records = self._missing(records, entity, columns, manifest)
        records = self._out_of_order(records, entity, manifest)
        return records, manifest

    def _duplicate(self, records, entity, manifest) -> list[dict]:
        rate = self.rates.get("duplicate", 0.0)
        if not records or rate <= 0:
            return records
        n = int(self.rng.binomial(len(records), rate))
        for _ in range(n):
            idx = int(self.rng.integers(len(records)))
            records.append(dict(records[idx]))
            manifest.append(
                {"entity": entity, "defect_type": "duplicate", "source_index": idx, "column": None}
            )
        return records

    def _missing(self, records, entity, columns, manifest) -> list[dict]:
        rate = self.rates.get("missing", 0.0)
        if not records or rate <= 0 or not columns:
            return records
        for i, rec in enumerate(records):
            if self.rng.random() < rate:
                column = str(self.rng.choice(columns))
                rec[column] = None
                manifest.append(
                    {
                        "entity": entity,
                        "defect_type": "missing",
                        "source_index": i,
                        "column": column,
                    }
                )
        return records

    def _out_of_order(self, records, entity, manifest) -> list[dict]:
        rate = self.rates.get("out_of_order", 0.0)
        if len(records) < 2 or rate <= 0:
            return records
        n = int(self.rng.binomial(len(records) - 1, rate))
        for _ in range(n):
            idx = int(self.rng.integers(len(records) - 1))
            records[idx], records[idx + 1] = records[idx + 1], records[idx]
            manifest.append(
                {
                    "entity": entity,
                    "defect_type": "out_of_order",
                    "source_index": idx,
                    "column": None,
                }
            )
        return records
