"""Clean ground truth must validate with zero errors (reconciliation contract).

Runs the per-batch catalog validation over 20-day defects-off small runs of
every project, plus unit regressions for the checker semantics: FKs resolve
against parents delivered in earlier batches, and entity tables may carry
several versions of one key per batch.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest

from common.schemas.dataset import DatasetSpec, FieldSpec, LoadClass
from common.validation import engine_validation
from common.validation.catalog_checks import KnownKeys, check_catalog_frame
from projects.registry import PROJECTS
from tests.test_m8_verification import _small_runner

#: Projects whose clean ground truth still has known generator bugs (strict
#: xfail: fixing the bug turns the case into an XPASS failure, prompting the
#: marker's removal). Empty: every project validates clean.
_XFAIL: dict[str, str] = {}


def _param(slug: str) -> object:
    marks = [pytest.mark.xfail(strict=True, reason=_XFAIL[slug])] if slug in _XFAIL else []
    return pytest.param(slug, marks=marks, id=slug)


@pytest.mark.parametrize("project", [_param(s) for s in PROJECTS])
def test_clean_ground_truth_has_zero_errors(tmp_path: Path, project: str) -> None:
    runner = _small_runner(tmp_path / project, project, defects=False)
    reports = engine_validation.validate_full(runner)
    assert len(reports) == 21  # day 0 + 20 days
    errors = [
        (day.isoformat(), f.check, f.entity, f.message)
        for day, rep in reports.items()
        for f in rep.errors
    ]
    assert not errors, errors[:5]


# ---- checker-semantics regressions (synthetic specs, no engine) -------------


def _spec(name: str, load_class: LoadClass, *fields: FieldSpec) -> DatasetSpec:
    return DatasetSpec(
        name=name,
        source_system="src",
        load_class=load_class,
        status="implemented",
        fields=list(fields),
    )


def _f(name: str, dtype: str = "Utf8", **kw: object) -> FieldSpec:
    return FieldSpec(name=name, dtype=dtype, description="x", **kw)  # type: ignore[arg-type]


def _ts(minute: int) -> datetime:
    return datetime(2025, 1, 1, 0, minute, tzinfo=UTC)


PARENT = _spec("parent", LoadClass.reference, _f("pid", primary_key=True))
CHILD = _spec(
    "child", LoadClass.event, _f("cid", primary_key=True), _f("pid", foreign_key="parent.pid")
)
ENT = _spec(
    "ent",
    LoadClass.entity,
    _f("eid", primary_key=True),
    _f("source_updated_at", "DatetimeUTC"),
)


def _checks(findings: list, check: str) -> list:
    return [f for f in findings if f.check == check]


def test_fk_to_parent_delivered_in_earlier_batch_is_not_flagged() -> None:
    known = KnownKeys({"parent": PARENT, "child": CHILD})
    known.update({"parent": pl.DataFrame({"pid": ["P1", "P2"]})})  # day-0 batch
    child = pl.DataFrame({"cid": ["C1"], "pid": ["P1"]})  # later batch, no parent frame
    out = check_catalog_frame(child, CHILD, parents={"child": child}, known_keys=known.as_mapping())
    assert _checks(out, "referential_integrity") == []


def test_dangling_fk_is_still_flagged() -> None:
    known = KnownKeys({"parent": PARENT, "child": CHILD})
    known.update({"parent": pl.DataFrame({"pid": ["P1"]})})
    child = pl.DataFrame({"cid": ["C1", "C2"], "pid": ["P1", "NOPE"]})
    out = check_catalog_frame(child, CHILD, known_keys=known.as_mapping())
    assert len(_checks(out, "referential_integrity")) == 1
    # Without any known keys or parents the check cannot run (unchanged behavior).
    assert _checks(check_catalog_frame(child, CHILD), "referential_integrity") == []


def test_fk_parent_in_same_batch_still_counts() -> None:
    child = pl.DataFrame({"cid": ["C1"], "pid": ["P9"]})
    parent = pl.DataFrame({"pid": ["P9"]})
    out = check_catalog_frame(child, CHILD, parents={"parent": parent}, known_keys={})
    assert _checks(out, "referential_integrity") == []


def test_entity_insert_then_update_in_one_batch_is_not_a_pk_violation() -> None:
    frame = pl.DataFrame({"eid": ["E1", "E1"], "source_updated_at": [_ts(1), _ts(2)]})
    assert _checks(check_catalog_frame(frame, ENT), "primary_key_unique") == []


def test_entity_exact_duplicate_version_is_still_a_pk_violation() -> None:
    frame = pl.DataFrame({"eid": ["E1", "E1"], "source_updated_at": [_ts(1), _ts(1)]})
    assert len(_checks(check_catalog_frame(frame, ENT), "primary_key_unique")) == 1


def test_event_duplicate_key_is_flagged() -> None:
    frame = pl.DataFrame({"cid": ["C1", "C1"], "pid": ["P1", "P1"]})
    assert len(_checks(check_catalog_frame(frame, CHILD), "primary_key_unique")) == 1


def test_snapshot_images_in_different_batches_are_not_duplicates() -> None:
    snap = _spec("snap", LoadClass.snapshot, _f("sid", primary_key=True), _f("_batch_id"))
    ok = pl.DataFrame({"sid": ["S1", "S1"], "_batch_id": ["B1", "B2"]})
    bad = pl.DataFrame({"sid": ["S1", "S1"], "_batch_id": ["B1", "B1"]})
    assert _checks(check_catalog_frame(ok, snap), "primary_key_unique") == []
    assert len(_checks(check_catalog_frame(bad, snap), "primary_key_unique")) == 1


def test_validate_batch_is_consistent_when_called_out_of_order(tmp_path: Path) -> None:
    runner = _small_runner(tmp_path, "dental_outpatient", defects=False, days=5)
    first = date(2025, 1, 1) - timedelta(days=1)
    in_order = [
        len(engine_validation.validate_batch(runner, first + timedelta(days=i)).errors)
        for i in range(6)
    ]
    again = [
        len(engine_validation.validate_batch(runner, first + timedelta(days=i)).errors)
        for i in (5, 2, 0)
    ]
    assert again == [in_order[5], in_order[2], in_order[0]]
