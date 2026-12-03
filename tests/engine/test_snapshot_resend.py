"""Snapshot-class tables are re-sent as full images on the snapshot weekday.

Landing contract: ``full_image`` snapshot tables deliver the current image of
every row on ``extract.snapshot_weekday`` (and on day 0); ``periodic_row``
tables are the exception (the project emits one new row per period).
"""

from __future__ import annotations

import io
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest
import yaml

from common.config.models import ProjectRunConfig
from common.contract import layout
from common.contract.batch import batch_id_for
from common.engine import checkpoint as ckpt
from common.engine.runner import ProjectRunner, _cache_name
from common.engine.truth import materialize
from common.schemas.dataset import LoadClass
from projects.registry import PROJECTS

REPO = Path(__file__).resolve().parents[2]
START = date(2025, 1, 1)
DAY0 = START - timedelta(days=1)
PROJECT_SLUGS = ["hospital_system", "behavioral_telehealth"]


def _build(tmp_path: Path, project: str, out: str = "out") -> ProjectRunner:
    run: dict[str, Any] = yaml.safe_load((REPO / f"projects/{project}/run.yaml").read_text())
    run["model_config"] = PROJECTS[project].small_fixture
    run["output"]["root"] = str(tmp_path / out)
    run["simulation"]["start_date"] = START.isoformat()
    run["defects"] = {"enabled": False, "rates": {}}
    run["scenarios"] = []
    run["checkpoint"] = {"every_days": 1, "retain_daily": 1000, "retain_month_end": False}
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / f"{out}.yaml"
    path.write_text(yaml.dump(run, sort_keys=False))
    return ProjectRunner(PROJECTS[project].definition(), ProjectRunConfig.from_yaml(path))


def _day(n: int) -> date:
    return START + timedelta(days=n - 1)


def _gt(runner: ProjectRunner, day: date, entity: str) -> pl.DataFrame | None:
    spec = runner.defn.catalog[entity]
    rel = layout.ground_truth_part(
        spec.source_system, entity, day, batch_id_for(runner.run.prefix, day)
    )
    if not runner.storage.exists(rel):
        return None
    return pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel)))


def _image_specs(runner: ProjectRunner) -> list[str]:
    return [
        n
        for n, s in sorted(runner.defn.catalog.items())
        if s.status == "implemented"
        and s.load_class is LoadClass.snapshot
        and s.snapshot_mode == "full_image"
    ]


@pytest.mark.parametrize("project", PROJECT_SLUGS)
def test_snapshot_weekday_delivers_full_image(tmp_path: Path, project: str) -> None:
    runner = _build(tmp_path, project)
    runner.init()
    runner.advance(_day(16))
    entities = _image_specs(runner)
    assert entities
    snapshot_days = [_day(n) for n in range(1, 17) if runner.run.snapshot_day(_day(n))]
    assert len(snapshot_days) >= 2
    for entity in entities:
        pk = runner.defn.catalog[entity].primary_keys()
        for day in snapshot_days:
            batch = _gt(runner, day, entity)
            truth = materialize(runner, day, entity)
            assert batch is not None, (entity, day)
            assert batch.select(pk).is_unique().all(), (entity, day)
            assert set(batch.select(pk).rows()) == set(truth.select(pk).rows()), (entity, day)
            previous = materialize(runner, day - timedelta(days=1), entity)
            assert set(previous.select(pk).rows()) <= set(batch.select(pk).rows())


@pytest.mark.parametrize("project", PROJECT_SLUGS)
def test_non_snapshot_days_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, project: str
) -> None:
    """Off-weekday batches carry only what the project emitted."""
    with_resend = _build(tmp_path, project, "a")
    with_resend.init()
    with_resend.advance(_day(16))
    monkeypatch.setattr(ProjectRunner, "_apply_snapshots", lambda self, state, day, em: None)
    plain = _build(tmp_path, project, "b")
    plain.init()
    plain.advance(_day(16))
    for entity in _image_specs(with_resend):
        for n in range(1, 17):
            day = _day(n)
            if with_resend.run.snapshot_day(day):
                continue
            a, b = _gt(with_resend, day, entity), _gt(plain, day, entity)
            assert (a is None) == (b is None), (entity, day)
            if a is not None and b is not None:
                assert a.equals(b), (entity, day)


def test_periodic_row_is_not_resent(toy_runner: ProjectRunner) -> None:
    toy_runner.init()
    toy_runner.advance(date(2025, 1, 30))
    spec = toy_runner.defn.catalog["queue_snapshot"]
    assert spec.snapshot_mode == "periodic_row"
    assert (
        _cache_name("queue_snapshot")
        not in ckpt.load_current(toy_runner.storage.local_path("state"))[1].tables
    )
    days = [d for d in (date(2025, 1, 5), date(2025, 1, 12), date(2025, 1, 19), date(2025, 1, 26))]
    for day in days:
        frame = _gt(toy_runner, day, "queue_snapshot")
        assert frame is not None and frame.height == 1, day


@pytest.mark.parametrize("project", PROJECT_SLUGS)
def test_cache_survives_checkpoints_and_rebuild(tmp_path: Path, project: str) -> None:
    straight = _build(tmp_path, project, "straight")
    straight.init()
    straight.advance(_day(16))

    split = _build(tmp_path, project, "split")
    split.init()
    split.advance(_day(8))
    resumed = _build(tmp_path, project, "split")  # fresh runner, same output
    resumed.advance(_day(16))

    tables = ckpt.load_current(resumed.storage.local_path("state"))[1].tables
    for entity in _image_specs(resumed):
        assert _cache_name(entity) in tables
    want = straight._capture_content_hashes(DAY0, _day(16))
    got = resumed._capture_content_hashes(DAY0, _day(16))
    assert want and want == got

    # Rebuild from the day before a snapshot weekday reproduces the batches.
    sunday = next(_day(n) for n in range(2, 17) if resumed.run.snapshot_day(_day(n)))
    resumed.rebuild(sunday - timedelta(days=1))
    assert resumed._capture_content_hashes(DAY0, _day(16)) == want


@pytest.mark.parametrize("project", PROJECT_SLUGS)
def test_legacy_checkpoint_cache_seeded_from_truth(tmp_path: Path, project: str) -> None:
    runner = _build(tmp_path, project)
    runner.init()
    runner.advance(_day(10))
    state_dir = runner.storage.local_path("state")
    day, state = ckpt.load_current(state_dir)
    original = {_cache_name(e): state.tables.pop(_cache_name(e)) for e in _image_specs(runner)}
    assert original
    runner._ensure_snapshot_caches(state, day)
    for name, frame in original.items():
        assert state.tables[name].equals(frame), name
