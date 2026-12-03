"""Regression tests for telehealth generator bugs found by the clean-truth validation.

1. every ``appointment_offer`` row (incl. the accepted image) keeps its ``decision_id``;
2. no null source timestamps in any entity/snapshot table (day-0 credentialing and
   employment rows used to omit them);
3. every booked slot's provider-week has a published capacity row (the capacity
   horizon used to stop at 6 weeks, the slot horizon is 8).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import polars as pl
import pytest
import yaml

from common.engine.runner import ProjectRunner
from common.schemas.dataset import LoadClass
from projects.registry import PROJECTS
from tests.telehealth.test_legacy_invariants import SLUG, START, _gt_all, _small_runner

REPO = Path(__file__).resolve().parents[2]

DAYS = 30
HORIZON = 56  # the full-config 8-week horizon (the small fixture's 21 days hid the bug)


@pytest.fixture(scope="module")
def bt(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    tmp = tmp_path_factory.mktemp("generator-bugs")
    base = yaml.safe_load((REPO / PROJECTS[SLUG].small_fixture).read_text())
    base["scheduling"]["rolling_horizon_days"] = HORIZON
    fixture = tmp / "telehealth_horizon56.yaml"
    fixture.write_text(yaml.dump(base, sort_keys=False))
    return _small_runner(tmp, model_config=str(fixture), days=DAYS)


def test_every_offer_decision_resolves(bt: ProjectRunner) -> None:
    offers = _gt_all(bt, "appointment_offer")
    decisions = _gt_all(bt, "routing_decision")
    assert offers.height
    assert offers["decision_id"].null_count() == 0
    known = decisions["decision_id"].unique()
    missing = offers.filter(~pl.col("decision_id").is_in(known.implode()))
    assert missing.height == 0, missing.head(3).to_dicts()


def test_no_null_source_timestamps(bt: ProjectRunner) -> None:
    checked = 0
    for name, spec in sorted(bt.defn.catalog.items()):
        if spec.status != "implemented" or spec.load_class not in (
            LoadClass.entity,
            LoadClass.snapshot,
        ):
            continue
        frame = _gt_all(bt, name, allow_empty=True)
        if not frame.height:
            continue
        for column in ("source_created_at", "source_updated_at"):
            assert column in frame.columns, (name, column)
            assert frame[column].null_count() == 0, (name, column)
        checked += 1
    assert checked >= 15


def _local_monday(start_at: datetime, tz: str) -> date:
    local = start_at.astimezone(ZoneInfo(tz))
    return local.date() - timedelta(days=local.weekday())


def _first_published(bt: ProjectRunner) -> dict[tuple[str, date], datetime]:
    capacity = _gt_all(bt, "provider_capacity")
    first = capacity.group_by("provider_id", "week_start").agg(
        pl.col("source_created_at").min().alias("published")
    )
    return {(p, w): t for p, w, t in first.iter_rows()}


def test_published_slots_have_published_capacity(bt: ProjectRunner) -> None:
    """Capacity covers the whole rolling horizon and extends as it advances."""
    lookup = _first_published(bt)
    tz_of = dict(_gt_all(bt, "provider").select("provider_id", "timezone").iter_rows())
    slots = _gt_all(bt, "slot").filter(pl.col("status") == "published")
    assert slots.height
    for r in slots.iter_rows(named=True):
        monday = _local_monday(r["start_at"], tz_of[r["provider_id"]])
        published = lookup.get((r["provider_id"], monday))
        assert published is not None, (r["provider_id"], monday)
        assert published <= r["published_at"], (r["provider_id"], monday)


def test_booked_slots_have_published_capacity(bt: ProjectRunner) -> None:
    lookup = _first_published(bt)
    tz_of = dict(_gt_all(bt, "provider").select("provider_id", "timezone").iter_rows())
    appts = _gt_all(bt, "appointment").select(
        "slot_id", "provider_id", pl.col("source_created_at").alias("booked_at")
    )
    slots = _gt_all(bt, "slot").unique("slot_id", keep="last").select("slot_id", "start_at")
    booked = appts.join(slots, on="slot_id")
    assert booked.height
    for r in booked.iter_rows(named=True):
        monday = _local_monday(r["start_at"], tz_of[r["provider_id"]])
        published = lookup.get((r["provider_id"], monday))
        assert published is not None, (r["provider_id"], monday)
        assert published <= r["booked_at"], (r["provider_id"], monday)


def test_capacity_covers_horizon_on_day_zero(bt: ProjectRunner) -> None:
    capacity = _gt_all(bt, "provider_capacity")
    day0 = START - timedelta(days=1)
    first_day = capacity.filter(pl.col("source_created_at").dt.date() == day0)
    last = day0 + timedelta(days=HORIZON)
    assert first_day["week_start"].max() == last - timedelta(days=last.weekday())
