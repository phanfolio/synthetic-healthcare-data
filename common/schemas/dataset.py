from __future__ import annotations

from pydantic import BaseModel, Field


class FieldSpec(BaseModel):
    """A single column of an expected dataset schema."""

    name: str
    dtype: str  # polars dtype name, e.g. "Utf8", "Int64", "Datetime"
    required: bool = True
    primary_key: bool = False
    foreign_key: str | None = None  # e.g. "patient.patient_id"

    model_config = {"extra": "forbid"}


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
