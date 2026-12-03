"""Dataset catalog model (ADR-010: the catalog is the single source of truth).

The new per-project catalogs (``projects/<p>/catalog.py``) declare every
entity with full metadata: load class, grain, business purpose, field-level
descriptions, timestamp roles, domains and foreign keys. Docs, validation and
the landing contract are all derived from these declarations.

Metadata added by ADR-010 carries defaults so the *legacy* transitional specs
in ``common/schemas/catalog.py`` keep constructing during the engine port; the
catalog-lint test (PLAN M1-1) enforces the real requirements — non-empty grain,
``load_class``, ``business_purpose``, field descriptions and ``ts_role`` on
timestamps — on the per-project catalogs.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

import polars as pl
from pydantic import BaseModel, Field, field_validator


class TsRole(StrEnum):
    """Meaning of a timestamp field (ADR-005). Drives leakage tests and docs."""

    occurred = "occurred"  # when it actually happened (simulated truth)
    recorded = "recorded"  # when the source system wrote it (>= occurred)
    scheduled = "scheduled"  # future-dated plan known at publish time
    planned = "planned"  # future-dated plan known at publish time
    effective_start = "effective_start"  # validity interval start
    effective_end = "effective_end"  # validity interval end
    source_created = "source_created"  # record bookkeeping (first write)
    source_updated = "source_updated"  # record bookkeeping (last write)
    extracted = "extracted"  # _extracted_at


class LoadClass(StrEnum):
    """How a table's rows are delivered downstream (§5.3)."""

    event = "event"  # append-only; recorded_at in the batch window
    entity = "entity"  # one row per change (I/U/D); source_updated_at in window
    snapshot = "snapshot"  # full image per snapshot_cadence
    reference = "reference"  # day 0, then only on change (full image)


class FieldSpec(BaseModel):
    """A single column of a dataset, with full contract metadata."""

    name: str
    dtype: str  # polars dtype name, e.g. "Utf8", "DatetimeUTC"
    required: bool = True
    primary_key: bool = False
    foreign_key: str | None = None  # "entity.field"
    ts_role: TsRole | None = None
    domain: list[str] | None = None  # categorical domain (validated)
    description: str = ""  # REQUIRED by catalog lint (non-empty)
    defect_eligible: bool = True  # missing/inconsistent defects may target it
    pii_synthetic: bool = False  # synthetic names/phones/emails (docs flag)

    model_config = {"extra": "forbid"}

    @field_validator("description")
    @classmethod
    def _description_str(cls, v: str) -> str:
        if not isinstance(v, str):
            raise ValueError("description must be a string")
        return v


class DatasetSpec(BaseModel):
    """A dataset (source-system table) with contract metadata."""

    name: str
    source_system: str
    load_class: LoadClass = LoadClass.event
    grain: str = ""  # REQUIRED by catalog lint (non-empty)
    business_purpose: str = ""
    update_behavior: str = ""
    known_imperfections: list[str] = Field(default_factory=list)
    downstream_uses: list[str] = Field(default_factory=list)
    unique_keys: list[list[str]] = Field(default_factory=list)
    native_format: Literal["csv", "ndjson", "parquet"] = "parquet"
    status: Literal["implemented", "planned"] = "planned"
    snapshot_cadence: Literal["daily", "weekly", "monthly"] | None = None
    # ``full_image``: the table is a master list and every snapshot day delivers
    # the current image of every row (engine-managed). ``periodic_row``: the
    # project itself emits one new row per snapshot period (e.g. a weekly
    # measurement) and the engine must NOT re-send history.
    snapshot_mode: Literal["full_image", "periodic_row"] = "full_image"
    fields: list[FieldSpec] = Field(default_factory=list)

    model_config = {"extra": "forbid"}

    def primary_keys(self) -> list[str]:
        return [f.name for f in self.fields if f.primary_key]

    def required_fields(self) -> list[str]:
        return [f.name for f in self.fields if f.required]

    def field_names(self) -> list[str]:
        return [f.name for f in self.fields]

    def foreign_keys(self) -> list[tuple[str, str]]:
        return [(f.name, f.foreign_key) for f in self.fields if f.foreign_key]

    def polars_schema(self) -> dict[str, pl.DataType]:
        """A typed Polars schema for every declared field."""
        return {f.name: dtype_to_polars(f.dtype) for f in self.fields}

    def field(self, name: str) -> FieldSpec | None:
        for f in self.fields:
            if f.name == name:
                return f
        return None


# Maps the :attr:`FieldSpec.dtype` names to concrete Polars data types.
# "Datetime" is a naive microsecond type (legacy specs); "DatetimeUTC" is the
# ADR-005 storage type for every exported timestamp.
_DTYPE_TO_POLARS: dict[str, pl.DataType] = {
    "Utf8": pl.Utf8,
    "String": pl.Utf8,
    "Int64": pl.Int64,
    "Int32": pl.Int32,
    "Int16": pl.Int16,
    "Float64": pl.Float64,
    "Boolean": pl.Boolean,
    "Date": pl.Date,
    "Datetime": pl.Datetime("us"),
    "DatetimeUTC": pl.Datetime("us", "UTC"),
}

#: dtypes that represent an instant in time and therefore need a ts_role.
TIMESTAMP_DTYPES = {"Datetime", "DatetimeUTC"}


def dtype_to_polars(dtype: str) -> pl.DataType:
    try:
        return _DTYPE_TO_POLARS[dtype]
    except KeyError as exc:  # pragma: no cover - defensive
        raise ValueError(f"unknown dtype {dtype!r}") from exc
