"""The day-stepped engine (ADR-001, ADR-002).

``Engine.run_day(state, day)`` is the single entry point of the live-forward
loop: bootstrap is the same call as the daily job, repeated. Handlers are pure
functions of ``(ctx, event)``; everything they touch (now, state, rng, emit,
schedule, cancel, transition) flows through :class:`Ctx`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

from common.engine.clock import US, day_bounds, day_end_us, day_start_us, to_us
from common.engine.state import SimState
from common.simulation.kernel import ScheduledEvent
from common.simulation.rng import RNGManager
from common.simulation.state_machine import LifecycleMachine, StateMachineError

#: A day's emissions: entity name -> records (business fields only; the
#: contract columns are attached by the batch writer).
Emissions = dict[str, list[dict[str, Any]]]

#: Handler: a pure function of (ctx, event).
Handler = Callable[["Ctx", Any], None]

#: Day hooks run before events / after events within the day window.
DayHook = Callable[["Ctx"], None]


@dataclass
class Ctx:
    """Everything a handler may touch for one ``run_day`` call.

    RNG generators are cached per ``keyed`` key for the duration of the day
    only (ADR-003); the cache dies with the Ctx.
    """

    day: date
    home_tz: ZoneInfo
    now_us: int  # advances as events pop; the day window bounds it
    state: SimState
    rng: RNGManager
    emissions: Emissions = field(default_factory=dict)
    #: model parameters (config/default.yaml) and the run configuration are
    #: read-only context for handlers (the engine closes over them).
    model_params: dict[str, Any] = field(default_factory=dict)
    run: Any = None
    _rng_cache: dict[tuple[str, tuple[Any, ...]], np.random.Generator] = field(
        default_factory=dict, repr=False
    )
    _machines: dict[str, LifecycleMachine] = field(default_factory=dict, repr=False)
    _emitted: int = 0

    # -- time --------------------------------------------------------------

    @property
    def now(self) -> datetime:
        return datetime.fromtimestamp(self.now_us / US, tz=UTC)

    @property
    def day_start_us(self) -> int:
        return day_start_us(self.day, self.home_tz)

    @property
    def day_end_us(self) -> int:
        return day_end_us(self.day, self.home_tz)

    def at_local(self, hour: int, minute: int = 0) -> int:
        """UTC microseconds for a wall time inside the current business day."""
        local = datetime.combine(self.day, time(hour, minute), tzinfo=self.home_tz)
        return to_us(local.astimezone(UTC))

    def local_dt(self, day: date, at: time) -> datetime:
        """A UTC instant for a local wall time (DST handled by the zone)."""
        return datetime.combine(day, at, tzinfo=self.home_tz).astimezone(UTC)

    # -- rng (day-scoped cache; ADR-003) ------------------------------------

    def keyed(self, name: str, *key: str | int) -> np.random.Generator:
        cache_key = (name, key)
        gen = self._rng_cache.get(cache_key)
        if gen is None:
            gen = self.rng.keyed(name, *key)
            self._rng_cache[cache_key] = gen
        return gen

    def derive_seed(self, name: str) -> int:
        return self.rng.derive_seed(name)

    # -- emission ----------------------------------------------------------

    def emit(self, entity: str, record: dict[str, Any]) -> None:
        """Collect a ground-truth record for the day's batch."""
        self.emissions.setdefault(entity, []).append(record)
        self._emitted += 1

    @property
    def emitted_count(self) -> int:
        return self._emitted

    # -- calendar ----------------------------------------------------------

    def schedule(
        self,
        at_us: int,
        priority: int,
        kind: str,
        key: str = "",
        payload: str | dict[str, Any] | None = None,
    ) -> int:
        return self.state.calendar.schedule(at_us, priority, kind, key, payload)

    def cancel(self, seq: int) -> None:
        self.state.calendar.cancel(seq)

    def schedule_at(
        self,
        at: datetime,
        priority: int,
        kind: str,
        key: str = "",
        payload: str | dict[str, Any] | None = None,
    ) -> int:
        return self.schedule(to_us(at), priority, kind, key, payload)

    def in_days(
        self,
        days: int,
        at_local: time,
        priority: int,
        kind: str,
        key: str = "",
        payload: str | dict[str, Any] | None = None,
    ) -> int:
        """Schedule ``days`` business days out at a local wall time."""
        local = datetime.combine(self.day + timedelta(days=days), at_local, tzinfo=self.home_tz)
        return self.schedule(to_us(local.astimezone(UTC)), priority, kind, key, payload)

    # -- lifecycle enforcement (ADR-008) -------------------------------------

    LIFECYCLE_KEY = "lifecycle_states"

    def _lifecycle_map(self, machine: str) -> dict[str, str]:
        root: dict[str, Any] = self.state.meta.setdefault(self.LIFECYCLE_KEY, {})
        machines: dict[str, str] = root.setdefault(machine, {})
        return machines

    def lifecycle_current(self, machine: str, entity_id: str) -> str | None:
        """The entity's current lifecycle state, or None if untracked."""
        return self._lifecycle_map(machine).get(entity_id)

    def track(self, machine: str, entity_id: str) -> str:
        """Register an entity at its machine's initial state (idempotent)."""
        m = self._machines.get(machine)
        if m is None:
            raise KeyError(f"unknown lifecycle machine {machine!r}")
        states = self._lifecycle_map(machine)
        current = states.get(entity_id)
        if current is not None:
            return current
        states[entity_id] = m.initial
        return m.initial

    def transition(self, machine: str, entity_id: str, new_state: str) -> None:
        """Apply a lifecycle transition; illegal transitions raise (ground truth)."""
        m = self._machines.get(machine)
        if m is None:
            raise KeyError(f"unknown lifecycle machine {machine!r}")
        current = self.track(machine, entity_id)
        if not m.allowed(current, new_state):
            raise StateMachineError(
                f"{m.name}: invalid transition {current!r} -> {new_state!r} "
                f"for entity {entity_id!r}"
            )
        self._lifecycle_map(machine)[entity_id] = new_state


class Engine:
    """The day-stepped engine: hooks + a totally ordered event calendar."""

    def __init__(
        self,
        home_timezone: str = "America/New_York",
        *,
        model_params: dict[str, Any] | None = None,
        run: Any = None,
    ) -> None:
        self.home_tz = ZoneInfo(home_timezone)
        self.model_params = model_params or {}
        self.run = run
        self._handlers: dict[str, Handler] = {}
        self._day_start_hooks: list[DayHook] = []
        self._day_end_hooks: list[DayHook] = []
        self._machines: dict[str, LifecycleMachine] = {}

    # -- wiring ------------------------------------------------------------

    def register(self, kind: str, handler: Handler) -> None:
        if kind in self._handlers:
            raise ValueError(f"handler for {kind!r} already registered")
        self._handlers[kind] = handler

    def on_day_start(self, hook: DayHook) -> None:
        self._day_start_hooks.append(hook)

    def on_day_end(self, hook: DayHook) -> None:
        self._day_end_hooks.append(hook)

    def register_machine(self, name: str, machine: LifecycleMachine) -> None:
        if name != machine.name:
            raise ValueError("machine name must match its registration key")
        self._machines[name] = machine

    def machines(self) -> dict[str, LifecycleMachine]:
        """The registered lifecycle machines (used to seed each Ctx)."""
        return dict(self._machines)

    # -- the core loop (ADR-001) ---------------------------------------------

    def run_day(self, state: SimState, day: date, rng: RNGManager) -> Emissions:
        """Advance one business day; returns the day's emissions.

        Ordering: day-start hooks, then all due calendar events in total
        ``(at_us, priority, seq)`` order, then day-end hooks. Hooks and
        handlers may schedule future events freely; anything beyond the day
        window stays in the calendar for later days.
        """
        start_dt, end_dt = day_bounds(day, self.home_tz)
        start_us, end_us = to_us(start_dt), to_us(end_dt)
        ctx = Ctx(
            day=day,
            home_tz=self.home_tz,
            now_us=start_us,
            state=state,
            rng=rng,
            model_params=self.model_params,
            run=self.run,
        )
        ctx._machines = dict(self._machines)

        for hook in self._day_start_hooks:
            hook(ctx)

        events: Iterator[ScheduledEvent] = state.calendar.pop_due(end_us)
        for event in events:
            ctx.now_us = event.at_us
            handler = self._handlers.get(event.kind)
            if handler is None:
                raise KeyError(
                    f"no handler registered for event kind {event.kind!r} "
                    f"(seq={event.seq}, at_us={event.at_us})"
                )
            handler(ctx, event)

        ctx.now_us = end_us - 1
        for hook in self._day_end_hooks:
            hook(ctx)

        # A stray event scheduled *before* this day (e.g. a past-dated
        # reminder scheduled late) still pops in order on the next run; it is
        # a model bug if it happens, so surface it loudly rather than lose it.
        return ctx.emissions
