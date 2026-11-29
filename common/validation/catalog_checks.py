"""Catalog-driven validation (PLAN M1-1 lint, M1-4 frame checks).

Two layers:

- :func:`lint_catalog` checks the *declaration* (metadata completeness, FK
  resolvability, ts_role coverage). It is what the docs generator and CI rely
  on; it replaces hand-written per-pipeline check lists.
- :func:`check_catalog_frame` checks a *frame* against its catalog spec:
  PK and unique-key uniqueness, required non-null, dtype, domain and FK
  resolution against parent frames.
"""

from __future__ import annotations

import polars as pl

from common.schemas.dataset import (
    TIMESTAMP_DTYPES,
    DatasetSpec,
)
from common.validation.checks import Finding


def lint_catalog(catalog: dict[str, DatasetSpec]) -> list[Finding]:
    """Metadata completeness and referential sanity of a project catalog."""
    findings: list[Finding] = []
    for name, spec in sorted(catalog.items()):
        tag = f"catalog[{name}]"

        if not spec.grain.strip():
            findings.append(
                Finding(
                    level="error",
                    check="catalog_grain",
                    entity=name,
                    message=f"{tag}: grain is empty",
                )
            )
        if not spec.business_purpose.strip():
            findings.append(
                Finding(
                    level="error",
                    check="catalog_purpose",
                    entity=name,
                    message=f"{tag}: business_purpose is empty",
                )
            )
        if not spec.update_behavior.strip():
            findings.append(
                Finding(
                    level="error",
                    check="catalog_update_behavior",
                    entity=name,
                    message=f"{tag}: update_behavior is empty",
                )
            )
        if not spec.primary_keys():
            findings.append(
                Finding(
                    level="error",
                    check="catalog_pk",
                    entity=name,
                    message=f"{tag}: no primary key declared",
                )
            )
        if len(spec.primary_keys()) > 1:
            findings.append(
                Finding(
                    level="error",
                    check="catalog_pk",
                    entity=name,
                    message=f"{tag}: composite primary key (ADR-009 wants a single-column PK)",
                )
            )
        if spec.load_class in ("snapshot", "entity") and not spec.fields:
            findings.append(
                Finding(
                    level="error",
                    check="catalog_fields",
                    entity=name,
                    message=f"{tag}: no fields declared",
                )
            )

        for f in spec.fields:
            if not f.description.strip():
                findings.append(
                    Finding(
                        level="error",
                        check="catalog_description",
                        entity=name,
                        message=f"{tag}: field {f.name!r} lacks a description",
                    )
                )
            if f.dtype in TIMESTAMP_DTYPES and f.ts_role is None:
                findings.append(
                    Finding(
                        level="error",
                        check="catalog_ts_role",
                        entity=name,
                        message=f"{tag}: timestamp field {f.name!r} lacks ts_role",
                    )
                )
            if f.foreign_key is not None:
                fk_entity, _, fk_field = f.foreign_key.partition(".")
                parent = catalog.get(fk_entity)
                if parent is None:
                    findings.append(
                        Finding(
                            level="error",
                            check="catalog_fk",
                            entity=name,
                            message=f"{tag}: FK {f.foreign_key!r} points at unknown entity",
                        )
                    )
                elif parent.field(fk_field) is None:
                    findings.append(
                        Finding(
                            level="error",
                            check="catalog_fk",
                            entity=name,
                            message=f"{tag}: FK {f.foreign_key!r} points at missing field",
                        )
                    )
            if f.primary_key and not f.required:
                findings.append(
                    Finding(
                        level="error",
                        check="catalog_pk",
                        entity=name,
                        message=f"{tag}: PK field {f.name!r} must be required",
                    )
                )
        for uk in spec.unique_keys:
            for col in uk:
                if spec.field(col) is None:
                    findings.append(
                        Finding(
                            level="error",
                            check="catalog_unique_key",
                            entity=name,
                            message=f"{tag}: unique key column {col!r} not declared",
                        )
                    )
    return findings


def _dtype_finding(
    spec: DatasetSpec, col: str, actual: pl.DataType, expected: pl.DataType
) -> Finding:
    return Finding(
        level="error",
        check="catalog_dtype",
        entity=spec.name,
        message=f"{spec.name}.{col}: dtype {actual} != catalog {expected}",
    )


def check_catalog_frame(
    frame: pl.DataFrame,
    spec: DatasetSpec,
    parents: dict[str, pl.DataFrame] | None = None,
) -> list[Finding]:
    """Validate a frame against its catalog spec (PK, unique, required, dtype, domain, FK)."""
    findings: list[Finding] = []
    parents = parents or {}
    cols = set(frame.columns)

    # PK uniqueness (missing PK column is a required-field finding too).
    pks = spec.primary_keys()
    if pks and set(pks) <= cols:
        dup = frame.group_by(pks).len().filter(pl.col("len") > 1)
        if dup.height:
            extra = int(dup["len"].sum() - dup.height)
            findings.append(
                Finding(
                    level="error",
                    check="primary_key_unique",
                    entity=spec.name,
                    message=f"{extra} duplicate row(s) on primary key {pks}",
                )
            )

    # Unique keys.
    for uk in spec.unique_keys:
        if set(uk) <= cols:
            dup = frame.group_by(uk).len().filter(pl.col("len") > 1)
            if dup.height:
                extra = int(dup["len"].sum() - dup.height)
                findings.append(
                    Finding(
                        level="error",
                        check="unique_key",
                        entity=spec.name,
                        message=f"{extra} duplicate row(s) on unique key {uk}",
                    )
                )

    # Required fields.
    for name in spec.required_fields():
        if name not in cols:
            findings.append(
                Finding(
                    level="error",
                    check="required_field",
                    entity=spec.name,
                    message=f"missing required column {name!r}",
                )
            )
            continue
        nulls = frame[name].null_count()
        if nulls:
            findings.append(
                Finding(
                    level="error",
                    check="required_field",
                    entity=spec.name,
                    message=f"column {name!r} has {nulls} null(s)",
                )
            )

    # Dtype match (declared columns only; extra columns are tolerated).
    expected = spec.polars_schema()
    for name, want in expected.items():
        if name not in cols:
            continue
        got = frame.schema[name]
        if got != want:
            findings.append(_dtype_finding(spec, name, got, want))

    # Domain.
    for f in spec.fields:
        if f.domain is None or f.name not in cols:
            continue
        actual = frame[f.name].drop_nulls().unique().to_list()
        stray = [v for v in actual if v not in set(f.domain)]
        if stray:
            findings.append(
                Finding(
                    level="error",
                    check="domain",
                    entity=spec.name,
                    message=f"column {f.name!r} has values outside its domain: {stray[:5]}",
                )
            )

    # FK resolution against parent frames.
    for fk_col, target in spec.foreign_keys():
        if fk_col not in cols:
            continue
        fk_entity, _, fk_field = target.partition(".")
        parent = parents.get(fk_entity)
        if parent is None or fk_field not in parent.columns:
            continue
        child = frame[fk_col].drop_nulls()
        if child.len() == 0:
            continue
        orphans = child.is_in(parent[fk_field].unique()).not_()
        n = int(orphans.sum())
        if n:
            findings.append(
                Finding(
                    level="error",
                    check="referential_integrity",
                    entity=spec.name,
                    message=f"{n} orphan value(s) in {fk_col!r} -> {target}",
                )
            )

    return findings


def check_catalog_frames(
    frames: dict[str, pl.DataFrame],
    catalog: dict[str, DatasetSpec],
) -> list[Finding]:
    """Validate every present frame against the catalog (parents = the frames)."""
    findings: list[Finding] = []
    for name, spec in catalog.items():
        frame = frames.get(name)
        if frame is None:
            continue
        findings.extend(check_catalog_frame(frame, spec, parents=frames))
    return findings
