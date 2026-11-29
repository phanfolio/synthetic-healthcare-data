"""The toy queue model on the day-stepped engine (PLAN M2-2).

Two servers, one FIFO queue. Each business day a Poisson count of arrivals
is drawn (keyed by day); each arrival joins the queue and triggers an
assignment attempt; services take a keyed duration; completions release the
server and trigger the next assignment. A weekly snapshot reports queue
depth. Latent service draws are exported under ``latent/service_draw``.

Every draw is keyed (ADR-003) and every transition goes through the job
lifecycle machine (ADR-008), so the toy is a faithful miniature of the
domain ports that follow in M3/M4.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import polars as pl
import yaml

from common.config.models import ProjectRunConfig
from common.engine.clock import US
from common.engine.engine import Ctx, Emissions, Engine
from common.simulation.kernel import (
    PRIORITY_ARRIVAL,
    PRIORITY_RELEASE,
)
from common.simulation.state_machine import LifecycleMachine
from common.utilities.ids import IdAllocator

from .catalog import ID_PREFIXES, TOY_CATALOG

JOB_MACHINE = LifecycleMachine(
    name="job",
    states={"queued", "in_service", "done"},
    transitions={
        "queued": {"in_service"},
        "in_service": {"done"},
    },
    initial="queued",
)

SERVERS_TABLE = "servers"
QUEUE_TABLE = "queue"
WIDGETS_TABLE = "widgets"

SERVER_IDS = ["SRV_1", "SRV_2"]


class ToyModel:
    """Config + handlers for the toy queue."""

    def __init__(self, params: dict[str, Any]) -> None:
        self.lam = float(params.get("arrivals_per_day", 8.0))
        self.lag_minutes = tuple(params.get("recorded_lag_minutes", [1, 30]))
        self.duration_shape = float(params.get("duration_shape", 2.0))
        self.duration_scale_minutes = float(params.get("duration_scale_minutes", 45.0))

    # -- day start: arrivals -------------------------------------------------

    def on_day_start(self, ctx: Ctx) -> None:
        count = int(ctx.keyed("toy.daily_count", ctx.day.toordinal()).poisson(self.lam))
        widgets = ctx.state.table(WIDGETS_TABLE)
        widget_ids = widgets["widget_id"].to_list() if widgets.height else []
        if not widget_ids:
            return
        for i in range(count):
            arrival_id = IdAllocator(
                ctx.state.counters, "arrival", ID_PREFIXES["arrival"]
            ).next_id()
            gen = ctx.keyed("toy.arrival", ctx.day.toordinal(), i)
            widget_id = str(widget_ids[int(gen.integers(len(widget_ids)))])
            # Keep the recorded lag safely inside the batch window (the toy
            # has no late-arrival machinery; M5's deferral queue handles the
            # general case in the real projects).
            fraction = float(gen.random()) * 0.95
            arrived_us = ctx.day_start_us + int(fraction * (ctx.day_end_us - ctx.day_start_us))
            occurred_at = _us_dt(arrived_us)
            lag = int(gen.integers(self.lag_minutes[0], self.lag_minutes[1] + 1))
            ctx.emit(
                "arrival",
                {
                    "arrival_id": arrival_id,
                    "widget_id": widget_id,
                    "occurred_at": occurred_at,
                    "recorded_at": occurred_at + timedelta(minutes=lag),
                },
            )
            # Latent output (ADR-007): the hidden service-time multiplier.
            ctx.emit(
                "latent/service_draw",
                {
                    "arrival_id": arrival_id,
                    "service_multiplier": round(float(gen.gamma(1.0, 1.0)), 6),
                },
            )
            ctx.track("job", arrival_id)
            # The queue entry materializes at the arrival instant, so waiting
            # time is real: the arrival_due event fires at arrived_us.
            ctx.schedule(
                arrived_us,
                PRIORITY_ARRIVAL,
                "toy.arrival_due",
                key=arrival_id,
                payload={},
            )

    def on_arrival_due(self, ctx: Ctx, event: Any) -> None:
        self._enqueue(ctx, event.key, ctx.now_us)
        self.try_assign(ctx)

    # -- queue and assignment --------------------------------------------------

    def _enqueue(self, ctx: Ctx, arrival_id: str, requested_us: int) -> None:
        queue = ctx.state.table(
            QUEUE_TABLE,
            schema={"requested_at_us": pl.Int64, "seq": pl.Int64, "arrival_id": pl.Utf8},
        )
        seq = ctx.state.bump("toy_queue_seq")
        ctx.state.set_table(
            QUEUE_TABLE,
            pl.concat(
                [
                    queue,
                    pl.DataFrame(
                        {
                            "requested_at_us": [requested_us],
                            "seq": [seq],
                            "arrival_id": [arrival_id],
                        },
                        schema={
                            "requested_at_us": pl.Int64,
                            "seq": pl.Int64,
                            "arrival_id": pl.Utf8,
                        },
                    ),
                ]
            ),
        )

    def _servers(self, ctx: Ctx) -> pl.DataFrame:
        return ctx.state.table(
            SERVERS_TABLE,
            schema={"server_id": pl.Utf8, "busy_until_us": pl.Int64, "arrival_id": pl.Utf8},
        )

    def try_assign(self, ctx: Ctx) -> None:
        """Assign queued jobs to free servers, FIFO by (requested_at, seq)."""
        servers = self._servers(ctx)
        queue = ctx.state.table(QUEUE_TABLE)
        if not queue.height:
            return
        queue = queue.sort(["requested_at_us", "seq"])
        keep_rows: list[dict[str, Any]] = []
        for row in queue.to_dicts():
            free = _first_free_server(servers, ctx.now_us)
            if free is None:
                keep_rows.append(row)
                continue
            arrival_id = row["arrival_id"]
            gen = ctx.keyed("toy.duration", arrival_id)
            minutes = max(1, int(gen.gamma(self.duration_shape, self.duration_scale_minutes)))
            busy_until = ctx.now_us + minutes * 60 * US
            servers = _set_server(servers, free, busy_until, arrival_id)
            ctx.transition("job", arrival_id, "in_service")
            ctx.schedule(
                busy_until,
                PRIORITY_RELEASE,
                "toy.service_done",
                key=arrival_id,
                payload={"server_id": free, "duration_minutes": minutes},
            )
        ctx.state.set_table(QUEUE_TABLE, pl.DataFrame(keep_rows, schema=queue.schema))
        ctx.state.set_table(SERVERS_TABLE, servers)

    # -- completions -------------------------------------------------------------

    def on_service_done(self, ctx: Ctx, event: Any) -> None:
        payload = event.payload_dict()
        server_id = str(payload["server_id"])
        duration = int(payload["duration_minutes"])
        occurred_at = _us_dt(ctx.now_us)
        gen = ctx.keyed("toy.record_lag", event.key)
        lag = int(gen.integers(self.lag_minutes[0], self.lag_minutes[1] + 1))
        service_id = IdAllocator(ctx.state.counters, "service", ID_PREFIXES["service"]).next_id()
        ctx.emit(
            "service",
            {
                "service_id": service_id,
                "arrival_id": event.key,
                "server_id": server_id,
                "duration_minutes": duration,
                "occurred_at": occurred_at,
                "recorded_at": occurred_at + timedelta(minutes=lag),
            },
        )
        ctx.transition("job", event.key, "done")
        servers = self._servers(ctx)
        ctx.state.set_table(SERVERS_TABLE, _set_server(servers, server_id, 0, None))
        self.try_assign(ctx)

    # -- day end: weekly snapshot --------------------------------------------------

    def on_day_end(self, ctx: Ctx) -> None:
        if ctx.day.weekday() != 6:  # Sunday snapshot cadence
            return
        queue = ctx.state.table(QUEUE_TABLE)
        snapshot_id = IdAllocator(
            ctx.state.counters, "queue_snapshot", ID_PREFIXES["queue_snapshot"]
        ).next_id()
        recorded = _us_dt(ctx.now_us)
        ctx.emit(
            "queue_snapshot",
            {
                "queue_snapshot_id": snapshot_id,
                "snapshot_date": ctx.day,
                "depth": queue.height,
                "source_created_at": recorded,
                "source_updated_at": recorded,
            },
        )


def _us_dt(us: int):
    from datetime import UTC, datetime

    return datetime.fromtimestamp(us / US, tz=UTC)


def _first_free_server(servers: pl.DataFrame, now_us: int) -> str | None:
    for row in servers.to_dicts():
        if int(row["busy_until_us"]) <= now_us:
            return str(row["server_id"])
    return None


def _set_server(
    servers: pl.DataFrame, server_id: str, busy_until_us: int, arrival_id: str | None
) -> pl.DataFrame:
    return servers.with_columns(
        pl.when(pl.col("server_id") == server_id)
        .then(pl.lit(busy_until_us, dtype=pl.Int64))
        .otherwise(pl.col("busy_until_us"))
        .alias("busy_until_us"),
        pl.when(pl.col("server_id") == server_id)
        .then(pl.lit(arrival_id, dtype=pl.Utf8))
        .otherwise(pl.col("arrival_id"))
        .alias("arrival_id"),
    )


def build_engine(run_config: ProjectRunConfig) -> Engine:
    """Wire the toy engine from its run config."""
    params_path = run_config.model_yaml
    params: dict[str, Any] = {}
    if params_path:
        import pathlib

        p = pathlib.Path(params_path)
        if p.exists():
            params = yaml.safe_load(p.read_text()) or {}
    model = ToyModel(params)

    engine = Engine(run_config.simulation.home_timezone)
    engine.register_machine("job", JOB_MACHINE)
    engine.register("toy.service_done", model.on_service_done)
    engine.register("toy.arrival_due", model.on_arrival_due)
    engine.on_day_start(model.on_day_start)
    engine.on_day_end(model.on_day_end)
    return engine


def init_state(ctx: Ctx, run_config: ProjectRunConfig) -> Emissions:
    """Day-0 content: the widget reference set and an empty, tracked system."""
    import pathlib

    params: dict[str, Any] = {}
    p = pathlib.Path(run_config.model_yaml)
    if p.exists():
        params = yaml.safe_load(p.read_text()) or {}
    widget_names = params.get("widgets", ["alpha", "beta", "gamma", "delta", "epsilon"])

    rows = {
        "widget": [
            {
                "widget_id": f"TOYW_{i + 1:08d}",
                "name": name,
                "weight_g": 100 + 10 * i,
            }
            for i, name in enumerate(widget_names)
        ]
    }
    schema = {"server_id": pl.Utf8, "busy_until_us": pl.Int64, "arrival_id": pl.Utf8}
    ctx.state.set_table(
        SERVERS_TABLE,
        pl.DataFrame(
            {
                "server_id": SERVER_IDS,
                "busy_until_us": [0, 0],
                "arrival_id": [None, None],
            },
            schema=schema,
        ),
    )
    widgets_frame = pl.DataFrame(rows["widget"], schema=TOY_CATALOG["widget"].polars_schema())
    ctx.state.set_table(WIDGETS_TABLE, widgets_frame)
    ctx.state.set_table(
        QUEUE_TABLE,
        pl.DataFrame(schema={"requested_at_us": pl.Int64, "seq": pl.Int64, "arrival_id": pl.Utf8}),
    )
    return rows
