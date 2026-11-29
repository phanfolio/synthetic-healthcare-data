from __future__ import annotations

import polars as pl
from pydantic import BaseModel, Field


class FieldSpec(BaseModel):
    """A single column of an expected dataset schema."""

    name: str
    dtype: str  # polars dtype name, e.g. "Utf8", "Int64", "Datetime"
    required: bool = True
    primary_key: bool = False
    foreign_key: str | None = None  # e.g. "patient.patient_id"

    model_config = {"extra": "forbid"}


# Maps the :attr:`FieldSpec.dtype` names to concrete Polars data types. Datetime
# fields are mapped to a naive microsecond type here; callers that know the data
# carries a time zone can wrap the result (see ``DatasetSpec.polars_schema``).
_DTYPE_TO_POLARS: dict[str, pl.DataType] = {
    "Utf8": pl.Utf8,
    "String": pl.Utf8,
    "Int64": pl.Int64,
    "Int32": pl.Int32,
    "Float64": pl.Float64,
    "Boolean": pl.Boolean,
    "Date": pl.Date,
    "Datetime": pl.Datetime("us"),
}


def dtype_to_polars(dtype: str) -> pl.DataType:
    try:
        return _DTYPE_TO_POLARS[dtype]
    except KeyError as exc:  # pragma: no cover - defensive
        raise ValueError(f"unknown dtype {dtype!r}") from exc


class DatasetSpec(BaseModel):
    """Expected schema for an exported dataset, used by validation."""

    name: str
    source_system: str
    grain: str | None = None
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
        """A typed Polars schema for every declared field.

        Datetime fields map to a naive ``Datetime("us")``. Frames built from this
        schema guarantee a concrete type for every known column (so empty frames
        and all-null columns stay typed) without asserting anything about columns
        the spec does not declare.
        """
        return {f.name: dtype_to_polars(f.dtype) for f in self.fields}
