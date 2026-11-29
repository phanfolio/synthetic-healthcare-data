"""Leakage tests (PLAN §9.4, SPEC §15/§20).

A landing row's occurred/recorded/source_*/extracted timestamps must all be
<= its batch cutoff; scheduled/planned fields may be future-dated only on
rows published before the cutoff. No landing table may carry a latent field
or ground-truth-only entity (catalog-tagged).
"""

from __future__ import annotations

import io
from datetime import date
from typing import Any

import polars as pl

from common.contract import layout
from common.contract.batch import batch_id_for
from common.validation.report import Finding


def check_batch_leakage(runner: Any, batch_date: date) -> list[Finding]:
    findings: list[Finding] = []
    batch_id = batch_id_for(runner.run.prefix, batch_date)
    control_rel = layout.control_record_path(batch_id, 1)
    if not runner.storage.exists(control_rel):
        return findings
    control = runner.storage.read_json(control_rel)
    cutoff = pl.Series([control["extracted_at"]]).str.to_datetime(time_zone="UTC")[0]

    for name, spec in runner.defn.catalog.items():
        if spec.status != "implemented":
            continue
        rel = layout.landing_part(spec.source_system, name, batch_date, batch_id, 1, "parquet")
        if not runner.storage.exists(rel):
            continue
        frame = pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel)))
        if not frame.height:
            continue
        ts_columns = [
            c
            for c in ("occurred_at", "recorded_at", "source_created_at", "source_updated_at")
            if c in frame.columns
        ]
        for column in ts_columns:
            late = frame.filter(pl.col(column) > cutoff)
            if late.height:
                findings.append(
                    Finding(
                        level="error",
                        check="leakage_cutoff",
                        entity=name,
                        message=f"{late.height} row(s) with {column} > cutoff {cutoff}",
                    )
                )
        del ts_columns
        # Scheduled/planned future fields are allowed only on rows whose
        # publication predates the cutoff (they're forecast-visible §9.4).
        for field in spec.fields:
            if (
                field.ts_role is not None
                and field.ts_role.value in ("scheduled", "planned")
                and field.name in frame.columns
                and "source_created_at" in frame.columns
            ):
                bad = frame.filter(
                    (pl.col(field.name) > cutoff) & (pl.col("source_created_at") > cutoff)
                )
                if bad.height:
                    findings.append(
                        Finding(
                            level="error",
                            check="leakage_future_plan",
                            entity=name,
                            message=(
                                f"{bad.height} row(s) publish future {field.name} "
                                "with a source_created_at after the cutoff"
                            ),
                        )
                    )
    return findings


def check_no_latent_in_landing(runner: Any) -> list[Finding]:
    findings: list[Finding] = []
    landing_dir = runner.storage.local_path("landing")
    if landing_dir.exists():
        for path in landing_dir.rglob("*"):
            if "latent" in str(path.relative_to(landing_dir)):
                findings.append(
                    Finding(
                        level="error",
                        check="latent_leak",
                        entity="_control",
                        message=f"latent output leaked into landing: {path}",
                    )
                )
    return findings


def check_forecast_feature_availability(
    runner: Any, entity: str, feature_date_column: str, lead_days: int
) -> list[Finding]:
    """Planned features for date X must FIRST appear >= lead days early (§9.4).

    Only the first knowledge counts: an update image on the feature day
    itself (e.g. an elective completing on its case date) is legitimate.
    """
    findings: list[Finding] = []
    spec = runner.defn.catalog.get(entity)
    if spec is None or spec.status != "implemented":
        return findings
    first_seen: dict[Any, date] = {}
    batch_dates = _delivered_batch_dates(runner, entity)
    for day in batch_dates:
        batch_id = batch_id_for(runner.run.prefix, day)
        rel = layout.landing_part(spec.source_system, entity, day, batch_id, 1, "parquet")
        if not runner.storage.exists(rel):
            continue
        frame = pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel)))
        if not frame.height or feature_date_column not in frame.columns:
            continue
        feature_days = frame[feature_date_column].dt.date().unique().to_list()
        for feature_day in feature_days:
            if isinstance(feature_day, date) and feature_day not in first_seen:
                first_seen[feature_day] = day
    for feature_day, seen_day in sorted(first_seen.items()):
        if (feature_day - seen_day).days < lead_days:
            findings.append(
                Finding(
                    level="error",
                    check="forecast_lead_violation",
                    entity=entity,
                    message=(
                        f"feature for {feature_day} first appeared in batch "
                        f"{seen_day} (< {lead_days} days lead)"
                    ),
                )
            )
    return findings


def _delivered_batch_dates(runner: Any, entity: str) -> list[date]:
    spec = runner.defn.catalog[entity]
    root = runner.storage.local_path(f"landing/{spec.source_system}/{entity}")
    if not root.exists():
        return []
    out: list[date] = []
    for part in sorted(root.glob("batch_date=*")):
        try:
            out.append(date.fromisoformat(part.name.split("=", 1)[1]))
        except ValueError:
            continue
    return out
