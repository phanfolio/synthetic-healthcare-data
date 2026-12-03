"""Toy engine tests (PLAN M2-2): the 2-server queue over 30 days."""

from __future__ import annotations

from datetime import date

import polars as pl

from common.validation.catalog_checks import check_catalog_frame


def _read_all(runner, day: date, entity: str) -> pl.DataFrame:
    from common.contract import layout
    from common.contract.batch import batch_id_for

    batch_id = batch_id_for(runner.run.prefix, day)
    rel = layout.ground_truth_part("toy_system", entity, day, batch_id)
    import io

    return pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel)))


def test_toy_runs_30_days_and_emits(toy_runner) -> None:
    toy_runner.init()
    summaries = toy_runner.advance(date(2025, 1, 30))
    assert len(summaries) == 30
    arrivals = sum(s.entities.get("arrival", 0) for s in summaries)
    services = sum(s.entities.get("service", 0) for s in summaries)
    assert arrivals > 0
    assert services > 0
    # The queue does real work: not everything completes same-day.
    widgets = _read_all(toy_runner, date(2024, 12, 31), "widget")
    assert widgets.height == 5


def test_every_service_references_a_prior_arrival(toy_runner) -> None:
    toy_runner.init()
    toy_runner.advance(date(2025, 1, 30))
    days = [date(2024, 12, 31)] + [date(2025, 1, d) for d in range(1, 31)]
    arrivals = pl.concat(
        [_read_all(toy_runner, d, "arrival") for d in days if _exists(toy_runner, d, "arrival")]
    )
    services = pl.concat(
        [_read_all(toy_runner, d, "service") for d in days if _exists(toy_runner, d, "service")]
    )
    orphan = services.filter(~pl.col("arrival_id").is_in(arrivals["arrival_id"].implode()))
    assert orphan.height == 0
    # Completion never precedes its arrival.
    joined = services.join(
        arrivals.select(["arrival_id", "occurred_at"]),
        on="arrival_id",
        suffix="_arr",
    )
    assert joined.filter(pl.col("occurred_at") < pl.col("occurred_at_arr")).height == 0


def _exists(runner, day: date, entity: str) -> bool:
    from common.contract import layout
    from common.contract.batch import batch_id_for

    rel = layout.ground_truth_part("toy_system", entity, day, batch_id_for(runner.run.prefix, day))
    return runner.storage.exists(rel)


def test_servers_never_double_booked(toy_runner) -> None:
    toy_runner.init()
    toy_runner.advance(date(2025, 1, 30))
    days = [date(2024, 12, 31)] + [date(2025, 1, d) for d in range(1, 31)]
    frames = [
        _read_all(toy_runner, d, "service") for d in days if _exists(toy_runner, d, "service")
    ]
    services = pl.concat(frames).sort("occurred_at")
    for server_id in ("SRV_1", "SRV_2"):
        rows = services.filter(pl.col("server_id") == server_id).sort("occurred_at")
        completions = rows["occurred_at"].to_list()
        assert completions == sorted(completions)
        # A server completes one job at a time: strictly increasing instants.
        assert len(set(completions)) == len(completions)


def test_snapshots_only_on_sundays(toy_runner) -> None:
    toy_runner.init()
    toy_runner.advance(date(2025, 1, 30))
    for day in (date(2025, 1, 5), date(2025, 1, 12), date(2025, 1, 19), date(2025, 1, 26)):
        assert _exists(toy_runner, day, "queue_snapshot"), day
    for day in (date(2025, 1, 6), date(2025, 1, 13)):
        assert not _exists(toy_runner, day, "queue_snapshot"), day


def test_latent_outputs_exist_and_never_in_landing(toy_runner) -> None:
    from common.contract import layout
    from common.contract.batch import batch_id_for

    toy_runner.init()
    toy_runner.advance(date(2025, 1, 15))
    day = date(2025, 1, 10)
    latent_rel = layout.latent_part("service_draw", day, batch_id_for(toy_runner.run.prefix, day))
    assert toy_runner.storage.exists(latent_rel)
    latent = pl.read_parquet(__import__("io").BytesIO(toy_runner.storage.read_bytes(latent_rel)))
    assert latent.height > 0
    # Latent never lands in the landing zone (leakage invariant, §9.4).
    assert not any("latent" in p for p in toy_runner.storage.list_dir("landing/toy_system"))


def test_catalog_validation_clean_on_ground_truth(toy_runner) -> None:
    toy_runner.init()
    toy_runner.advance(date(2025, 1, 20))
    frames = {
        name: _read_all(toy_runner, date(2025, 1, 15), name) for name in ("arrival", "service")
    }
    for name, frame in frames.items():
        findings = check_catalog_frame(frame, toy_runner.defn.catalog[name])
        assert not findings, [f.message for f in findings]


def test_lifecycle_transitions_enforced() -> None:
    """Illegal transitions raise in ground truth (ADR-008), via Ctx.transition."""
    from zoneinfo import ZoneInfo

    import pytest

    from common.engine.engine import Ctx
    from common.engine.state import SimState
    from common.simulation.rng import RNGManager
    from common.simulation.state_machine import LifecycleMachine, StateMachineError

    machine = LifecycleMachine(
        "job",
        states={"queued", "in_service", "done"},
        transitions={"queued": {"in_service"}, "in_service": {"done"}},
        initial="queued",
    )
    state = SimState()
    ctx = Ctx(
        day=date(2025, 1, 1),
        home_tz=ZoneInfo("America/New_York"),
        now_us=0,
        state=state,
        rng=RNGManager(1),
    )
    ctx._machines = {"job": machine}
    ctx.track("job", "TOYA_00000001")
    assert ctx.lifecycle_current("job", "TOYA_00000001") == "queued"
    with pytest.raises(StateMachineError):
        ctx.transition("job", "TOYA_00000001", "done")  # queued -> done is illegal
    ctx.transition("job", "TOYA_00000001", "in_service")
    assert ctx.lifecycle_current("job", "TOYA_00000001") == "in_service"
    ctx.transition("job", "TOYA_00000001", "done")
    with pytest.raises(StateMachineError):
        ctx.transition("job", "TOYA_00000001", "queued")  # done is terminal
