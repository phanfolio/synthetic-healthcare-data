"""Standard landing columns injected per table class (PLAN §5.2).

The catalog declares *business* fields only; the contract columns every
downstream consumer relies on are derived here so they can never drift
between projects:

- every landing row: ``_batch_id``, ``_delivery_seq``, ``_extracted_at``;
- ``entity`` rows additionally: ``_op``, ``source_created_at``,
  ``source_updated_at``;
- ``snapshot`` rows additionally: ``source_created_at``, ``source_updated_at``;
- ``event`` rows additionally: ``occurred_at``, ``recorded_at``.

Standard columns are appended only when the catalog does not already declare
them (some event tables name their own occurrence times).
"""

from __future__ import annotations

import polars as pl

from common.schemas.dataset import (
    DatasetSpec,
    FieldSpec,
    LoadClass,
    TsRole,
    dtype_to_polars,
)


def _std(
    name: str,
    dtype: str,
    description: str,
    *,
    ts_role: TsRole | None = None,
    domain: list[str] | None = None,
    defect_eligible: bool = True,
) -> FieldSpec:
    return FieldSpec(
        name=name,
        dtype=dtype,
        description=description,
        ts_role=ts_role,
        domain=domain,
        defect_eligible=defect_eligible,
    )


def batch_columns() -> list[FieldSpec]:
    """Columns present on every landing row (§5.2)."""
    return [
        _std(
            "_batch_id",
            "Utf8",
            "Logical batch id, e.g. HS_20250314; groups all rows of one delivery day.",
            domain=[],
            defect_eligible=False,
        ),
        _std(
            "_delivery_seq",
            "Int32",
            "1 for the first delivery; >=2 for re-deliveries (replay, partial redelivery).",
            defect_eligible=False,
        ),
        _std(
            "_extracted_at",
            "DatetimeUTC",
            "Extraction instant of this delivery (day D+1 at the local cutoff, in UTC).",
            ts_role=TsRole.extracted,
            defect_eligible=False,
        ),
    ]


def _entity_columns() -> list[FieldSpec]:
    return [
        _std(
            "_op",
            "Utf8",
            "Change type: I insert, U update, D delete (row is the full image after the change).",
            domain=["I", "U", "D"],
            defect_eligible=False,
        ),
        _std(
            "source_created_at",
            "DatetimeUTC",
            "First creation of the record in the source system.",
            ts_role=TsRole.source_created,
        ),
        _std(
            "source_updated_at",
            "DatetimeUTC",
            "Last modification of the record in the source system.",
            ts_role=TsRole.source_updated,
        ),
    ]


def _snapshot_columns() -> list[FieldSpec]:
    return [
        _std(
            "source_created_at",
            "DatetimeUTC",
            "First creation of the record in the source system.",
            ts_role=TsRole.source_created,
        ),
        _std(
            "source_updated_at",
            "DatetimeUTC",
            "Last modification of the record in the source system.",
            ts_role=TsRole.source_updated,
        ),
    ]


def _event_columns() -> list[FieldSpec]:
    return [
        _std(
            "occurred_at",
            "DatetimeUTC",
            "When the event actually happened (simulated truth).",
            ts_role=TsRole.occurred,
        ),
        _std(
            "recorded_at",
            "DatetimeUTC",
            "When the source system wrote the event (>= occurred_at; lag is modeled).",
            ts_role=TsRole.recorded,
        ),
    ]


def class_columns(load_class: LoadClass) -> list[FieldSpec]:
    """The standard columns beyond the batch columns for a table class."""
    if load_class is LoadClass.entity:
        return _entity_columns()
    if load_class is LoadClass.snapshot:
        return _snapshot_columns()
    if load_class is LoadClass.event:
        return _event_columns()
    return []


def with_contract_columns(spec: DatasetSpec) -> DatasetSpec:
    """A copy of ``spec`` whose fields include the class's standard columns."""
    declared = {f.name for f in spec.fields}
    additions = batch_columns() + class_columns(spec.load_class)
    fields = list(spec.fields) + [f for f in additions if f.name not in declared]
    return spec.model_copy(update={"fields": fields})


def derived_schema(spec: DatasetSpec) -> dict[str, pl.DataType]:
    """Polars schema of the delivered (landing) frame for ``spec``."""
    full = with_contract_columns(spec)
    return {f.name: dtype_to_polars(f.dtype) for f in full.fields}
