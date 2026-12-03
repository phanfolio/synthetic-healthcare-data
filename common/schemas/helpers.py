"""Shared builders for project catalogs.

``field_spec`` and ``dataset_spec`` keep per-project ``catalog.py`` declarations
short; every project catalog imports them (usually aliased ``_f`` / ``_spec``)
instead of defining its own copy.
"""

from __future__ import annotations

from common.schemas.dataset import DatasetSpec, FieldSpec, LoadClass, TsRole


def field_spec(
    name: str,
    dtype: str,
    description: str,
    *,
    required: bool = True,
    pk: bool = False,
    fk: str | None = None,
    ts: TsRole | None = None,
    domain: list[str] | None = None,
    defect_eligible: bool = True,
    pii: bool = False,
) -> FieldSpec:
    """Build a :class:`FieldSpec` with short keyword names."""
    return FieldSpec(
        name=name,
        dtype=dtype,
        description=description,
        required=required,
        primary_key=pk,
        foreign_key=fk,
        ts_role=ts,
        domain=domain,
        defect_eligible=defect_eligible,
        pii_synthetic=pii,
    )


def dataset_spec(
    name: str,
    system: str,
    load: LoadClass,
    grain: str,
    purpose: str,
    update: str,
    native: str,
    *fields: FieldSpec,
    status: str = "implemented",
    imperfections: list[str] | None = None,
    uses: list[str] | None = None,
    unique_keys: list[list[str]] | None = None,
    cadence: str | None = None,
) -> DatasetSpec:
    """Build a :class:`DatasetSpec` from positional metadata plus its fields."""
    return DatasetSpec(
        name=name,
        source_system=system,
        load_class=load,
        grain=grain,
        business_purpose=purpose,
        update_behavior=update,
        known_imperfections=imperfections or [],
        downstream_uses=uses or [],
        unique_keys=unique_keys or [],
        native_format=native,  # type: ignore[arg-type]
        status=status,  # type: ignore[arg-type]
        snapshot_cadence=cadence,  # type: ignore[arg-type]
        fields=list(fields),
    )
