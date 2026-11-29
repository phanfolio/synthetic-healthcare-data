"""Per-batch defect injection (ADR-012).

Defects are applied to each clean batch to produce the delivered batch.
Randomness comes from keyed streams (``defects.<type>`` keyed by entity and
batch date), so checkpoints carry no RNG state and re-running a day
reproduces the same defects.

M2 implements the stateless row/cell types the engine port needs
(``duplicate``, ``missing``); M5 adds the remaining catalog of §5.6.1,
including the stateful ones (deferral queue, schema drift, replays) that
persist in ``defect_state``.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np

from common.contract.columns import with_contract_columns
from common.exporters.frames import serialize_value
from common.schemas.dataset import DatasetSpec

#: Stateless defect types available in the M2 engine core.
STATELESS_TYPES = ("duplicate", "missing")


def _serialize(value: Any) -> str | None:
    return serialize_value(value)


def _details(extra: dict[str, Any]) -> str:
    return json.dumps(extra, sort_keys=True, default=str) if extra else "{}"


class BatchDefectInjector:
    """Injects representation defects into one clean entity batch.

    ``rates`` maps a defect type to a probability. Unknown types raise (the
    full 13-type catalog lands in M5; this class grows by addition).
    """

    def __init__(self, rates: dict[str, float]) -> None:
        known = set(getattr(self, "known_types", STATELESS_TYPES))
        unknown = set(rates) - known
        if unknown:
            raise ValueError(f"unknown defect rate key(s): {sorted(unknown)}")
        for key, prob in rates.items():
            if not 0.0 <= prob <= 1.0:
                raise ValueError(f"defect rate {key!r} must be in [0, 1], got {prob}")
        self.rates = rates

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
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Return ``(delivered records, manifest rows)`` for one entity batch."""
        delivered = [dict(r) for r in records]
        manifest: list[dict[str, Any]] = []
        if self.rates.get("duplicate", 0.0) > 0:
            delivered = self._duplicate(
                rng, delivered, manifest, spec, batch_id, delivery_seq, batch_date
            )
        if self.rates.get("missing", 0.0) > 0:
            delivered = self._missing(
                rng, delivered, manifest, spec, batch_id, delivery_seq, batch_date
            )
        return delivered, manifest

    # -- shared manifest row ---------------------------------------------------

    def _row(
        self,
        manifest: list[dict[str, Any]],
        *,
        batch_id: str,
        delivery_seq: int,
        batch_date: Any,
        spec: DatasetSpec,
        defect_type: str,
        pk_value: Any,
        n: int,
        column: str | None = None,
        original_value: Any = None,
        injected_value: Any = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        manifest.append(
            {
                "defect_id": f"{batch_id}-d{delivery_seq}-{n:03d}",
                "batch_id": batch_id,
                "delivery_seq": delivery_seq,
                "batch_date": batch_date,
                "entity": spec.name,
                "source_system": spec.source_system,
                "defect_type": defect_type,
                "pk_value": _serialize(pk_value),
                "column": column,
                "original_value": _serialize(original_value),
                "injected_value": _serialize(injected_value),
                "details": _details(details or {}),
            }
        )

    def _pk_of(self, spec: DatasetSpec, record: dict[str, Any]) -> Any:
        pk = spec.primary_keys()
        return record.get(pk[0]) if pk else None

    # -- duplicate ---------------------------------------------------------------

    def _duplicate(
        self,
        rng: np.random.Generator,
        records: list[dict[str, Any]],
        manifest: list[dict[str, Any]],
        spec: DatasetSpec,
        batch_id: str,
        delivery_seq: int,
        batch_date: Any,
    ) -> list[dict[str, Any]]:
        rate = self.rates.get("duplicate", 0.0)
        out = list(records)
        if not out or rate <= 0:
            return out
        n = int(rng.binomial(len(out), rate))
        for _ in range(n):
            idx = int(rng.integers(len(out)))
            source = out[idx]
            copy = dict(source)
            out.append(copy)
            self._row(
                manifest,
                batch_id=batch_id,
                delivery_seq=delivery_seq,
                batch_date=batch_date,
                spec=spec,
                defect_type="duplicate",
                pk_value=self._pk_of(spec, copy),
                n=len(manifest) + 1,
                details={"duplicate_of_pk": _serialize(self._pk_of(spec, source))},
            )
        return out

    # -- missing -----------------------------------------------------------------

    def _missing(
        self,
        rng: np.random.Generator,
        records: list[dict[str, Any]],
        manifest: list[dict[str, Any]],
        spec: DatasetSpec,
        batch_id: str,
        delivery_seq: int,
        batch_date: Any,
    ) -> list[dict[str, Any]]:
        rate = self.rates.get("missing", 0.0)
        if not records or rate <= 0:
            return records
        pk = set(spec.primary_keys())
        full = with_contract_columns(spec)
        eligible = [
            f.name
            for f in full.fields
            if f.defect_eligible
            and f.name not in pk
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
            self._row(
                manifest,
                batch_id=batch_id,
                delivery_seq=delivery_seq,
                batch_date=batch_date,
                spec=spec,
                defect_type="missing",
                pk_value=self._pk_of(spec, record),
                n=len(manifest) + 1,
                column=column,
                original_value=original,
                injected_value=None,
            )
        return records
