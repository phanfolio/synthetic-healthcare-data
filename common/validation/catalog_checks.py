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

from collections.abc import Mapping

import polars as pl

from common.schemas.dataset import (
    TIMESTAMP_DTYPES,
    DatasetSpec,
    LoadClass,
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


def fk_targets(catalog: dict[str, DatasetSpec]) -> dict[str, set[str]]:
    """``entity -> {field}`` for every column some implemented child FK points at."""
    targets: dict[str, set[str]] = {}
    for spec in catalog.values():
        if spec.status != "implemented":
            continue
        for _col, target in spec.foreign_keys():
            ent, _, fld = target.partition(".")
            targets.setdefault(ent, set()).add(fld)
    return targets


class KnownKeys:
    """Cumulative parent-key sets, advanced one delivered batch at a time.

    A child FK is valid if its parent key was delivered in ANY batch up to and
    including the one being checked (day-0 reference/snapshot tables and
    entity rows from prior days are legitimate parents). Only FK-target
    columns are retained and each batch is read once, so a full-history
    validation stays linear in the number of batches.
    """

    def __init__(self, catalog: dict[str, DatasetSpec]) -> None:
        self._targets = fk_targets(catalog)
        self._keys: dict[str, pl.Series] = {}

    def update(self, frames: Mapping[str, pl.DataFrame]) -> None:
        for ent, fields in self._targets.items():
            frame = frames.get(ent)
            if frame is None:
                continue
            for fld in fields:
                if fld not in frame.columns:
                    continue
                new = frame[fld].drop_nulls().unique()
                key = f"{ent}.{fld}"
                old = self._keys.get(key)
                self._keys[key] = new if old is None else pl.concat([old, new]).unique()

    def as_mapping(self) -> Mapping[str, pl.Series]:
        return self._keys


def _version_cols(spec: DatasetSpec, cols: set[str]) -> list[str]:
    """Columns that distinguish legitimate versions of one key (landing contract).

    Entity tables deliver one row per change (I then U, possibly in one batch),
    so the identity of a row is (key, ``source_updated_at``). Snapshot and
    reference tables deliver one image per key *per batch*. Event tables are
    append-only: the key alone must be unique.
    """
    if spec.load_class is LoadClass.entity:
        return [c for c in ("source_updated_at",) if c in cols]
    if spec.load_class in (LoadClass.snapshot, LoadClass.reference):
        return [c for c in ("_batch_id",) if c in cols]
    return []


def check_catalog_frame(
    frame: pl.DataFrame,
    spec: DatasetSpec,
    parents: dict[str, pl.DataFrame] | None = None,
    known_keys: Mapping[str, pl.Series] | None = None,
) -> list[Finding]:
    """Validate a frame against its catalog spec (PK, unique, required, dtype, domain, FK).

    FKs resolve against ``parents`` (frames of the same batch) UNION
    ``known_keys`` (``"entity.field"`` -> key values delivered in earlier
    batches, see :class:`KnownKeys`). PK/unique-key uniqueness is per
    row-version, see :func:`_version_cols`.
    """
    findings: list[Finding] = []
    parents = parents or {}
    known_keys = known_keys or {}
    cols = set(frame.columns)
    versions = _version_cols(spec, cols)

    # PK uniqueness (missing PK column is a required-field finding too).
    pks = spec.primary_keys()
    if pks and set(pks) <= cols:
        dup = frame.group_by([*pks, *versions]).len().filter(pl.col("len") > 1)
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
            dup = frame.group_by([*uk, *versions]).len().filter(pl.col("len") > 1)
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
        has_col = parent is not None and fk_field in parent.columns
        parent_vals = parent[fk_field] if parent is not None and has_col else None
        prior = known_keys.get(target)
        if parent_vals is None and prior is None:
            continue
        child = frame[fk_col].drop_nulls()
        if child.len() == 0:
            continue
        valid = (
            parent_vals
            if prior is None
            else prior
            if parent_vals is None
            else pl.concat([prior, parent_vals.cast(prior.dtype)])
        )
        orphans = child.is_in(valid.unique().implode()).not_()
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
