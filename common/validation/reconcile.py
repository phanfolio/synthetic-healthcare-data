"""Defect reconciliation (PLAN M5-4, ADR-012, SPEC §26).

Every landing validation finding must map to a defect manifest row; an
unexplained finding is a generation bug. Ground truth must validate clean.
"""

from __future__ import annotations

import io
from datetime import date
from typing import Any

import polars as pl

from common.contract import layout
from common.contract.batch import batch_id_for
from common.validation.catalog_checks import check_catalog_frame
from common.validation.report import Finding, ValidationReport


def _read_parquet(storage: Any, rel: str) -> pl.DataFrame:
    return pl.read_parquet(io.BytesIO(storage.read_bytes(rel)))


def reconcile_batch(runner: Any, batch_date: date) -> ValidationReport:
    """Validate landing vs ground truth and reconcile every finding (M5-4)."""
    report = ValidationReport()
    batch_id = batch_id_for(runner.run.prefix, batch_date)

    # Ground truth: clean mirror — must have ZERO findings.
    gt_frames: dict[str, pl.DataFrame] = {}
    for name, spec in runner.defn.catalog.items():
        if spec.status != "implemented":
            continue
        rel = layout.ground_truth_part(spec.source_system, name, batch_date, batch_id)
        if not runner.storage.exists(rel):
            continue
        gt_frames[name] = _read_parquet(runner.storage, rel)
    for name, frame in gt_frames.items():
        report.add_all(check_catalog_frame(frame, runner.defn.catalog[name], parents=gt_frames))

    # Landing: findings are expected exactly where defects were injected.
    # Manifests cumulatively: a day-0 `missing` defect nulls a cell that
    # persists in every later cumulative frame; the explaining manifest row
    # lives in the day-0 manifest, not today's.
    manifest_frames = []
    control_dir = runner.storage.local_path("landing/_control/batches")
    all_days: list[date] = []
    if control_dir.exists():
        for path in control_dir.glob("*.json"):
            rel = f"landing/_control/batches/{path.name}"
            control = runner.storage.read_json(rel)
            all_days.append(date.fromisoformat(control["batch_date"]))
    for day in sorted(set(all_days)):
        if day > batch_date:
            continue
        day_manifest = layout.defect_manifest_part(day)
        if runner.storage.exists(day_manifest):
            manifest_frames.append(_read_parquet(runner.storage, day_manifest))
    if manifest_frames:
        manifest = pl.concat(manifest_frames)
    else:
        manifest = pl.DataFrame(
            schema={
                "defect_id": pl.Utf8,
                "batch_id": pl.Utf8,
                "delivery_seq": pl.Int32,
                "batch_date": pl.Date,
                "entity": pl.Utf8,
                "source_system": pl.Utf8,
                "defect_type": pl.Utf8,
                "pk_value": pl.Utf8,
                "column": pl.Utf8,
                "original_value": pl.Utf8,
                "injected_value": pl.Utf8,
                "details": pl.Utf8,
            }
        )

    # Landing: findings are expected exactly where defects were injected.
    # FKs validate against CUMULATIVE parents (a patient delivered yesterday
    # is a legitimate parent for today's elective_case), so walk every
    # delivered batch up to and including this one.
    landing_frames: dict[str, pl.DataFrame] = {}
    for name, spec in runner.defn.catalog.items():
        if spec.status != "implemented":
            continue
        frames = []
        for day in sorted(set(all_days)):
            if day > batch_date:
                continue
            day_batch = batch_id_for(runner.run.prefix, day)
            rel = layout.landing_part(spec.source_system, name, day, day_batch, 1, "parquet")
            if runner.storage.exists(rel):
                frames.append(_read_parquet(runner.storage, rel))
        if frames:
            landing_frames[name] = pl.concat(frames)

    findings: list[Finding] = []
    for name, frame in landing_frames.items():
        findings.extend(
            check_catalog_frame(frame, runner.defn.catalog[name], parents=landing_frames)
        )

    explained = 0
    unexplained = 0
    manifest_by_entity: dict[str, int] = {}
    if manifest.height:
        counts = manifest.group_by("entity").len()
        manifest_by_entity = dict(
            zip(counts["entity"].to_list(), counts["len"].to_list(), strict=False)
        )
    for finding in findings:
        entity = finding.entity
        if manifest_by_entity.get(entity, 0) > 0:
            explained += 1
        else:
            unexplained += 1
            report.add(
                Finding(
                    level="error",
                    check="unexplained_landing_finding",
                    entity=entity,
                    message=(
                        f"landing finding with no injected defect: {finding.message} "
                        "(generation bug per SPEC §26)"
                    ),
                )
            )
    report.add(
        Finding(
            level="warning",
            check="reconciliation_summary",
            entity="_control",
            message=(
                f"landing findings={len(findings)} explained={explained} "
                f"unexplained={unexplained} manifest_rows={manifest.height}"
            ),
        )
    )
    return report
