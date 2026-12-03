"""Hospital flows on the day-stepped engine (PLAN §6.H.2, M3-2 … M3-10).

All per-event state is dict stores in ``SimState.meta`` (see ``core``): O(1)
access, JSON-native (instants are epoch microseconds), checkpointed with the
state. Polars frames appear only at emission boundaries.

Sections: demand + ED flow (M3-2/M3-3), inpatient beds and transfers (M3-4),
discharge coordination (M3-5), workforce and capacity (M3-6), bed lifecycle
and EVS (M3-7), electives (M3-8), finance (M3-10).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from math import ceil, floor
from typing import Any

from common.engine.clock import to_us
from common.engine.engine import Ctx
from common.simulation.kernel import (
    PRIORITY_ARRIVAL,
    PRIORITY_COMPLETION,
    PRIORITY_RELEASE,
    PRIORITY_SNAPSHOT,
)
from common.utilities.ids import IdAllocator
from common.utilities.money import to_cents

from ..catalog import ID_PREFIXES
from .core import (
    BARRIERS,
    BED_QUEUE,
    BEDS,
    ELECTIVES,
    ENC,
    EVS,
    OT_WEEK,
    PATIENTS,
    PLANS,
    ROSTER,
    SPACES,
    STAFFED,
    WORKED,
    Population,
)

DAY_SHIFT_START = time(7, 0)
NIGHT_SHIFT_START = time(19, 0)
US = 1_000_000


def _dt(us: int) -> datetime:
    return datetime.fromtimestamp(us / US, tz=UTC)


# ---------------------------------------------------------------------------
# Small helpers


def _alloc(ctx: Ctx, entity: str) -> IdAllocator:
    return IdAllocator(ctx.state.counters, entity, ID_PREFIXES[entity])


def _lag_minutes(ctx: Ctx, stream: str, key: str) -> int:
    lo, hi = ctx.model_params["adt"]["recorded_lag_minutes"]
    return int(ctx.keyed(stream, key).integers(lo, hi + 1))


def _weighted_index(gen: Any, weights: list[float]) -> int:
    total = sum(weights)
    r = float(gen.random()) * total
    acc = 0.0
    for i, w in enumerate(weights):
        acc += w
        if r <= acc:
            return i
    return len(weights) - 1


def _weighted_pick(gen: Any, names: list[str], weights: list[float]) -> str:
    return names[_weighted_index(gen, weights)]


def _scenario_cut(ctx: Ctx, kind: str) -> float:
    for spec in ctx.run.scenarios:
        if spec.kind == kind and spec.active_on(ctx.day):
            return spec.magnitude
    return 0.0


def _scenario_mult(ctx: Ctx, kind: str, default: float = 1.0) -> float:
    mult = default
    for spec in ctx.run.scenarios:
        if spec.kind == kind and spec.active_on(ctx.day):
            mult *= 1.0 + spec.magnitude
    return mult


def _scenario_flag(ctx: Ctx, kind: str) -> bool:
    return any(spec.kind == kind and spec.active_on(ctx.day) for spec in ctx.run.scenarios)


def _holiday_or_weekend_factor(ctx: Ctx) -> float:
    if ctx.day.isoformat() in ctx.state.meta.get("holidays", {}):
        return ctx.model_params["calendar"]["holiday_factor"]
    if ctx.day.weekday() >= 5:
        return ctx.model_params["calendar"]["weekend_factor"]
    return 1.0


def _monthly_factor(ctx: Ctx) -> float:
    return ctx.model_params["calendar"]["monthly_factors"][ctx.day.month - 1]


def _emit_adt(
    ctx: Ctx,
    event_type: str,
    *,
    patient_id: str,
    encounter_id: str | None,
    occurred_us: int,
    event_code: str | None = None,
    from_department: str | None = None,
    to_department: str | None = None,
    bed_id: str | None = None,
    diverted_to: str | None = None,
) -> None:
    occurred_at = _dt(occurred_us)
    ctx.emit(
        "adt_event",
        {
            "adt_event_id": _alloc(ctx, "adt_event").next_id(),
            "event_type": event_type,
            "event_code": event_code or "",
            "patient_id": patient_id,
            "encounter_id": encounter_id,
            "from_department_id": from_department,
            "to_department_id": to_department,
            "bed_id": bed_id,
            "diverted_to_facility_id": diverted_to,
            "occurred_at": occurred_at,
            "recorded_at": occurred_at
            + timedelta(minutes=_lag_minutes(ctx, "hs.adt.lag", event_type)),
        },
    )


def _emit_encounter_image(ctx: Ctx, enc: dict[str, Any], now_us: int) -> None:
    """Emit the encounter entity image (full row, current status)."""
    now = _dt(now_us)
    ctx.emit(
        "encounter",
        {
            "encounter_id": enc["encounter_id"],
            "patient_id": enc["patient_id"],
            "facility_id": enc["facility_id"],
            "department_id": enc["department_id"],
            "encounter_class": enc["encounter_class"],
            "arrival_mode": enc["arrival_mode"],
            "esi_level": enc["esi"] or None,
            "admit_dx": enc["admit_dx"],
            "discharge_dx": enc["discharge_dx"],
            # Null until the encounter ends (the planned disposition is internal).
            "discharge_disposition": enc["disposition"] if enc["occurred_to_us"] else None,
            "occurred_from": _dt(enc["registered_us"]),
            "occurred_to": _dt(enc["occurred_to_us"]) if enc["occurred_to_us"] else None,
            "status": enc["status"],
            "source_created_at": _dt(enc["registered_us"]),
            "source_updated_at": now,
        },
    )


def _emit_encounter_diagnosis(ctx: Ctx, enc: dict[str, Any], now_us: int) -> None:
    dx = enc["admit_dx"] or _draw_dx(ctx, enc["encounter_id"])
    now = _dt(now_us)
    ctx.emit(
        "encounter_diagnosis",
        {
            "encounter_diagnosis_id": _alloc(ctx, "encounter_diagnosis").next_id(),
            "encounter_id": enc["encounter_id"],
            "code": f"F{int(ctx.keyed('hs.dxcode', enc['encounter_id']).integers(1, 99)):02d}.9",
            "description": dx,
            "principal": True,
            "occurred_at": now,
            "recorded_at": now + timedelta(minutes=_lag_minutes(ctx, "hs.adt.lag", "dx")),
        },
    )


def _draw_dx(ctx: Ctx, key: str) -> str:
    dx = ctx.model_params["diagnoses"]
    return str(dx[int(ctx.keyed("hs.dx", key).integers(len(dx)))])


def _new_encounter_store(
    ctx: Ctx,
    *,
    encounter_id: str,
    patient_id: str,
    facility_id: str,
    encounter_class: str,
    department_id: str,
    arrival_mode: str,
    admit_dx: str,
    registered_us: int,
) -> dict[str, Any]:
    enc = {
        "encounter_id": encounter_id,
        "patient_id": patient_id,
        "facility_id": facility_id,
        "encounter_class": encounter_class,
        "status": "registered",
        "department_id": department_id,
        "bed_id": None,
        "esi": 0,
        "registered_us": registered_us,
        "admitted_us": 0,
        "los_draw_hours": 0.0,
        "med_ready_us": 0,
        "disposition": "",
        "service_line_id": "",
        "admit_dx": admit_dx,
        "discharge_dx": "",
        "occurred_to_us": 0,
        "discharged_early": False,
        "arrival_mode": arrival_mode,
    }
    ctx.state.meta[ENC][encounter_id] = enc
    return enc


# ---------------------------------------------------------------------------
# The flows


class HospitalFlows:
    """All hospital hooks and handlers, closed over the model config."""

    def __init__(self, params: dict[str, Any], population: Population) -> None:
        self.params = params
        self.population = population

    @property
    def ed_cfg(self) -> dict[str, Any]:
        return self.params["ed"]

    @property
    def ip_cfg(self) -> dict[str, Any]:
        return self.params["inpatient"]

    # ------------------------------------------------------------------
    # Day start

    def on_day_start(self, ctx: Ctx) -> None:
        # ADR-004 hygiene: resolved barriers and closed bed assignments are
        # no longer needed by future processing; terminal encounter lifecycle
        # entries can go too. Without these prunes the meta store (and thus
        # every checkpoint) grows linearly with admissions (§9.6 size budget).
        barriers = ctx.state.meta[BARRIERS]
        for bid in [b for b, v in barriers.items() if v.get("resolved_us")]:
            barriers.pop(bid, None)
        assignment = ctx.state.meta.get("assignment", {})
        # Closed assignments: their end image was emitted at discharge.
        # Keys of live assignments are discovered from open encounters.
        live_keys = {
            f"{e['encounter_id']}:{e['bed_id']}"
            for e in ctx.state.meta[ENC].values()
            if e.get("bed_id")
        }
        for key in [k for k in assignment if k not in live_keys]:
            assignment.pop(key, None)
        lifecycle = ctx.state.meta.get("lifecycle_states", {}).get("encounter", {})
        for eid in [e for e, s in lifecycle.items() if s in ("discharged", "lwbs", "left_ama")]:
            lifecycle.pop(eid, None)
        # Prune consumed state so long runs stay O(1) per day.
        today_iso = ctx.day.isoformat()
        ctx.state.meta[ROSTER] = [r for r in ctx.state.meta[ROSTER] if r["shift_date"] >= today_iso]
        ctx.state.meta[ELECTIVES] = {
            cid: case
            for cid, case in ctx.state.meta[ELECTIVES].items()
            if case["status"] == "scheduled"
        }
        self._manage_bed_closures(ctx)
        self._publish_next_week_shifts(ctx)
        self._draw_ed_arrivals(ctx)
        self._book_electives(ctx)
        self._run_elective_cases(ctx)
        self._process_callouts(ctx)
        self._schedule_capacity_snapshots(ctx)
        self._process_evs_queue(ctx)

    def _manage_bed_closures(self, ctx: Ctx) -> None:
        """``bed_maintenance_closure`` scenarios (M3-3, PLAN §6.H.3 line 716).

        A closure is planned ``BED_CLOSURE_LEAD_DAYS`` ahead: the
        ``bed_closure`` rows land in the plan day's batch with the whole
        window known (forecast-visible before the start), unoccupied beds
        block at the window start, and occupied ones block on their
        in-window discharge. The record persists in ``meta`` (JSON-native)
        so checkpoints and replays reproduce it exactly; ids are drawn
        from a stream keyed by the window start, so the bed selection is
        deterministic in every process.
        """
        closures = ctx.state.meta.setdefault("bed_closures", {})
        today = ctx.day.toordinal()
        for spec in ctx.run.scenarios:
            if spec.kind != "bed_maintenance_closure" or spec.name in closures:
                continue
            plan_day = spec.start - timedelta(days=BED_CLOSURE_LEAD_DAYS)
            if ctx.day < plan_day:
                continue
            end = spec.end or (spec.start + timedelta(days=14))
            facility_id = spec.targets.get("facility_id", "HFAC_00000001")
            gen = ctx.keyed("hs.bed_closure", spec.start.toordinal())
            facility_depts = {
                dept_id
                for dept_id, dept in ctx.state.meta["departments"].items()
                if dept["facility_id"] == facility_id
            }
            pool = sorted(
                bed_id
                for bed_id, bed in ctx.state.meta[BEDS].items()
                if bed["department_id"] in facility_depts
            )
            count = max(1, round(spec.magnitude * len(pool))) if pool else 0
            shuffled = list(pool)
            for i in range(len(shuffled) - 1, 0, -1):
                j = int(gen.integers(0, i + 1))
                shuffled[i], shuffled[j] = shuffled[j], shuffled[i]
            chosen = shuffled[:count]
            closures[spec.name] = {
                "bed_ids": chosen,
                "start_ord": spec.start.toordinal(),
                "end_ord": end.toordinal(),
            }
            if not chosen:
                continue
            # Forecast rows: planned_at < start_at and the full window is
            # known ahead (the leakage check only bounds the audit columns,
            # not schedule-window fields).
            planned_at = ctx.local_dt(ctx.day, time(8, 0))
            start_at = ctx.local_dt(spec.start, time(7, 0))
            end_at = ctx.local_dt(end, time(19, 0))
            for bed_id in chosen:
                ctx.emit(
                    "bed_closure",
                    {
                        "bed_closure_id": _alloc(ctx, "bed_closure").next_id(),
                        "bed_id": bed_id,
                        "reason": "maintenance",
                        "planned_at": planned_at,
                        "start_at": start_at,
                        "end_at": end_at,
                        "source_created_at": planned_at,
                        "source_updated_at": planned_at,
                    },
                )
        # Activate / release: through the window, sweep any chosen bed that
        # is currently available into blocked maintenance (beds occupied at
        # the start block on their in-window discharge; beds freed mid-window
        # block the next morning). Release the morning after the window ends.
        for closure in closures.values():
            if not closure["bed_ids"]:
                continue
            beds = ctx.state.meta[BEDS]
            if closure["start_ord"] <= today <= closure["end_ord"]:
                for bed_id in closure["bed_ids"]:
                    bed = beds.get(bed_id)
                    if bed is not None and bed["status"] == "available":
                        _mark_bed(ctx, bed_id, "blocked_maintenance", "closure_start")
            elif today > closure["end_ord"]:
                for bed_id in closure["bed_ids"]:
                    bed = beds.get(bed_id)
                    if bed is not None and bed["status"] == "blocked_maintenance":
                        _mark_bed(ctx, bed_id, "available", "closure_end")

    # -- shift publication (M3-6) --------------------------------------------

    def publish_initial_roster(self, ctx: Ctx) -> None:
        """Day-0 schedule initialization: the first ``weeks_ahead + 1`` weeks.

        A hospital at go-live already has published schedules; the extra week
        covers the boundary until the Thursday publication cadence takes over
        (publication is idempotent per calendar day, so overlap is safe).
        """
        weeks = self.params["workforce"].get("publication_weeks_ahead", 4)
        for k in range(weeks + 1):
            week_start = ctx.day + timedelta(days=7 * k)
            self._publish_week(ctx, week_start, ctx.now_us)

    def _publish_next_week_shifts(self, ctx: Ctx) -> None:
        weeks = self.params["workforce"].get("publication_weeks_ahead", 4)
        if ctx.day.weekday() != 3:  # Thursday
            return
        published_us = ctx.at_local(10, 0)
        week_start = ctx.day + timedelta(days=7 * weeks)
        self._publish_week(ctx, week_start, published_us)

    def _publish_week(self, ctx: Ctx, week_start: date, published_us: int) -> None:
        capacity_cut = 1.0 - _scenario_cut(ctx, "staffed_capacity_reduction")
        roster: list[dict[str, Any]] = ctx.state.meta[ROSTER]
        covered = {r["shift_date"] for r in roster}
        for day_offset in range(7):
            shift_date = week_start + timedelta(days=day_offset)
            if shift_date.isoformat() in covered:
                continue  # publication is idempotent per calendar day
            if shift_date.weekday() >= 5 and not self.params["workforce"].get(
                "weekend_shifts", True
            ):
                continue
            for dept_id, dept in ctx.state.meta["departments"].items():
                if dept["unit_type"] == "ed":
                    continue
                beds = dept["licensed_beds"]
                staffed_target = float(self.params["workforce"].get("staffing_ratio_of_beds", 1.0))
                n_rn = max(2, ceil(beds * staffed_target / dept["per_rn"]))
                if _scenario_cut(ctx, "staffed_capacity_reduction") > 0:
                    n_rn = max(1, floor(n_rn * capacity_cut))
                pool = ctx.state.meta["department_employees"].get(dept_id, [])
                if not pool:
                    continue
                # One permutation per (dept, date): day and night slots draw
                # disjoint employees, so nobody is double-shifted (§9.3).
                gen = ctx.keyed(
                    "hs.shift.roster", dept_id, shift_date.isoformat(), ctx.day.toordinal()
                )
                order = [int(i) for i in gen.permutation(len(pool))]
                day_slots = order[:n_rn]
                night_slots = order[n_rn : 2 * n_rn]
                for shift_type, slots in (("day", day_slots), ("night", night_slots)):
                    for slot in slots:
                        employee = dict(pool[slot])
                        planned_shift_id = _alloc(ctx, "planned_shift").next_id()
                        start_at = ctx.local_dt(
                            shift_date,
                            DAY_SHIFT_START if shift_type == "day" else NIGHT_SHIFT_START,
                        )
                        end_at = start_at + timedelta(hours=12)
                        ctx.emit(
                            "planned_shift",
                            {
                                "planned_shift_id": planned_shift_id,
                                "employee_id": employee["employee_id"],
                                "department_id": dept_id,
                                "shift_template_id": "HSFT_00000001"
                                if shift_type == "day"
                                else "HSFT_00000002",
                                "shift_date": shift_date,
                                "shift_type": shift_type,
                                "start_at": start_at,
                                "end_at": end_at,
                                "published_at": _dt(published_us),
                                "status": "published",
                                "source_created_at": _dt(published_us),
                                "source_updated_at": _dt(published_us),
                            },
                        )
                        roster.append(
                            {
                                "planned_shift_id": planned_shift_id,
                                "employee_id": employee["employee_id"],
                                "department_id": dept_id,
                                "shift_date": shift_date.isoformat(),
                                "shift_type": shift_type,
                                "start_us": to_us(start_at),
                                "end_us": to_us(end_at),
                                "role": "registered_nurse",
                            }
                        )

    def _pick_employee(
        self, ctx: Ctx, department_id: str, shift_date: date, shift_type: str, slot: int
    ) -> dict[str, Any] | None:
        pool = ctx.state.meta["department_employees"].get(department_id, [])
        if not pool:
            return None
        gen = ctx.keyed("hs.shift.pick", department_id, shift_date.isoformat(), shift_type, slot)
        return dict(pool[int(gen.integers(len(pool)))])

    # -- ED demand (M3-2, M3-3) ------------------------------------------------

    def _draw_ed_arrivals(self, ctx: Ctx) -> None:
        lam_mult = _scenario_mult(ctx, "seasonal_surge") * _scenario_mult(ctx, "ed_demand_spike")
        base = self.ed_cfg["arrival_rate_per_day"]
        hour_profile = self.ed_cfg["hourly_profile"]
        total_mult = _monthly_factor(ctx) * _holiday_or_weekend_factor(ctx) * lam_mult
        for facility_id, ed_dept_id in ctx.state.meta["ed_departments"].items():
            lam = base.get(facility_id, base["default"]) * total_mult
            gen = ctx.keyed("hs.ed.daily_count", facility_id, ctx.day.toordinal())
            count = int(gen.poisson(lam))
            for i in range(count):
                arrival_gen = ctx.keyed("hs.ed.arrival", facility_id, ctx.day.toordinal(), i)
                hour = _weighted_index(arrival_gen, hour_profile)
                minute = int(arrival_gen.integers(60))
                arrived_us = ctx.at_local(hour, minute)
                if arrived_us <= ctx.now_us:
                    arrived_us = ctx.now_us + 60 * US
                ambulance = bool(arrival_gen.random() < self.ed_cfg["ambulance_share"])
                self._register_arrival(ctx, facility_id, ed_dept_id, arrived_us, ambulance, i)

    def _register_arrival(
        self,
        ctx: Ctx,
        facility_id: str,
        ed_department_id: str,
        arrived_us: int,
        ambulance: bool,
        index: int,
        acute: bool = False,
        patient_id: str | None = None,
    ) -> None:
        # Diversion when the ED is saturated (M3-3 rule 3).
        free_spaces = _free_ed_spaces(ctx, facility_id)
        queue_len = _open_bed_queue_len(ctx, facility_id)
        if (
            ambulance
            and free_spaces == 0
            and queue_len >= self.ed_cfg["diversion_threshold_queue"]
            and ctx.keyed("hs.ed.divert", facility_id, ctx.day.toordinal(), index).random()
            < self.ed_cfg["diversion_share"]
        ):
            other = [f for f in ctx.state.meta["ed_departments"] if f != facility_id]
            to_facility = other[0] if other else facility_id
            patient = self.population.new_patient(ctx, facility_id)
            ctx.emit("patient", patient)
            _emit_adt(
                ctx,
                "diverted",
                patient_id=patient["patient_id"],
                encounter_id=None,
                occurred_us=arrived_us,
                to_department=ed_department_id,
                diverted_to=to_facility,
            )
            return

        # A returning arrival carries its patient identity (readmission of
        # the SAME patient, SPEC Q8); a fresh arrival draws/creates one.
        if patient_id is None:
            patient_id = self._patient_for_arrival(ctx, facility_id, arrived_us, index)
        else:
            row = ctx.state.meta[PATIENTS].get(patient_id)
            if row is None:
                return
        encounter_id = _alloc(ctx, "encounter").next_id()
        ctx.track("encounter", encounter_id)
        dx = _draw_dx(ctx, encounter_id)
        _emit_adt(
            ctx,
            "registered",
            patient_id=patient_id,
            encounter_id=encounter_id,
            occurred_us=arrived_us,
            event_code="A04",
            to_department=ed_department_id,
        )
        enc = _new_encounter_store(
            ctx,
            encounter_id=encounter_id,
            patient_id=patient_id,
            facility_id=facility_id,
            encounter_class="ed_visit",
            department_id=ed_department_id,
            arrival_mode="ambulance" if ambulance else "walk_in",
            admit_dx=dx,
            registered_us=arrived_us,
        )
        if acute:
            enc["acute"] = True
        ctx.emit(
            "encounter",
            {
                "encounter_id": encounter_id,
                "patient_id": patient_id,
                "facility_id": facility_id,
                "department_id": ed_department_id,
                "encounter_class": "ed_visit",
                "arrival_mode": "ambulance" if ambulance else "walk_in",
                "esi_level": None,
                "admit_dx": dx,
                "discharge_dx": "",
                "discharge_disposition": None,
                "occurred_from": _dt(arrived_us),
                "occurred_to": None,
                "status": "registered",
                "source_created_at": _dt(arrived_us),
                "source_updated_at": _dt(arrived_us),
            },
        )
        triage_wait = int(
            ctx.keyed("hs.ed.triage_wait", encounter_id).integers(
                self.ed_cfg["triage_wait_minutes"][0],
                self.ed_cfg["triage_wait_minutes"][1] + 1,
            )
        )
        ctx.schedule(
            arrived_us + triage_wait * 60 * US,
            PRIORITY_ARRIVAL,
            "hs.triage_due",
            key=encounter_id,
        )

    def _patient_for_arrival(self, ctx: Ctx, facility_id: str, arrived_us: int, index: int) -> str:
        """A returning patient (readmission/revisit) or a brand-new one."""
        registry: dict[str, Any] = ctx.state.meta[PATIENTS]
        candidates = [
            (pid, row)
            for pid, row in registry.items()
            if row["home_facility_id"] == facility_id and row["last_discharge_us"] > 0
        ]
        gen = ctx.keyed("hs.ed.returning_pick", facility_id, ctx.day.toordinal(), index)
        if candidates and gen.random() < self.params["returning"]["revisit_share"]:
            pid, row = candidates[int(gen.integers(len(candidates)))]
            row["first_seen_us"] = min(row["first_seen_us"], arrived_us)
            return pid
        patient = self.population.new_patient(ctx, facility_id)
        ctx.emit("patient", patient)
        return patient["patient_id"]

    # -- ED flow handlers (M3-3) -------------------------------------------------

    def on_triage_due(self, ctx: Ctx, event: Any) -> None:
        encounter_id = event.key
        enc = ctx.state.meta[ENC].get(encounter_id)
        if enc is None or enc["status"] != "registered":
            return
        gen = ctx.keyed("hs.ed.esi", encounter_id)
        mix = self.ed_cfg.get("esi_mix_acute") if enc.get("acute") else self.ed_cfg["esi_mix"]
        esi = _weighted_index(gen, mix or self.ed_cfg["esi_mix"]) + 1
        _emit_adt(
            ctx,
            "triaged",
            patient_id=enc["patient_id"],
            encounter_id=encounter_id,
            occurred_us=ctx.now_us,
            to_department=enc["department_id"],
        )
        ctx.emit("latent/acuity", {"encounter_id": encounter_id, "esi_level": esi})
        enc["status"] = "triaged"
        enc["esi"] = esi
        ctx.transition("encounter", encounter_id, "triaged")
        space_id = _take_ed_space(ctx, enc["facility_id"], encounter_id, ctx.now_us)
        if space_id is None:
            self._schedule_lwbs_check(ctx, encounter_id)
            return
        enc["status"] = "in_ed"
        ctx.transition("encounter", encounter_id, "in_ed")
        self._schedule_ed_outcome(ctx, enc, esi, ctx.now_us)

    def _schedule_lwbs_check(self, ctx: Ctx, encounter_id: str) -> None:
        ctx.schedule(
            ctx.now_us + int(self.ed_cfg["lwbs_check_minutes"] * 60 * US),
            PRIORITY_ARRIVAL,
            "hs.lwbs_check",
            key=encounter_id,
        )

    def on_lwbs_check(self, ctx: Ctx, event: Any) -> None:
        encounter_id = event.key
        enc = ctx.state.meta[ENC].get(encounter_id)
        if enc is None or enc["status"] != "triaged":
            return
        wait_hours = max((ctx.now_us - enc["registered_us"]) / 3.6e9, 0.25)
        hazard = min(
            self.ed_cfg["lwbs_base_hazard_per_hour"]
            * (1.0 + wait_hours / self.ed_cfg["lwbs_wait_scale_hours"]),
            0.5,
        )
        gen = ctx.keyed("hs.ed.lwbs", encounter_id, ctx.now_us // 1_800_000_000)
        if gen.random() < hazard:
            _emit_adt(
                ctx,
                "lwbs",
                patient_id=enc["patient_id"],
                encounter_id=encounter_id,
                occurred_us=ctx.now_us,
            )
            enc["status"] = "lwbs"
            enc["occurred_to_us"] = ctx.now_us
            enc["disposition"] = "lwbs"
            ctx.transition("encounter", encounter_id, "lwbs")
            _emit_encounter_image(ctx, enc, ctx.now_us)
            del ctx.state.meta[ENC][encounter_id]
            return
        space_id = _take_ed_space(ctx, enc["facility_id"], encounter_id, ctx.now_us)
        if space_id is not None:
            enc["status"] = "in_ed"
            ctx.transition("encounter", encounter_id, "in_ed")
            self._schedule_ed_outcome(ctx, enc, enc["esi"] or 3, ctx.now_us)
            return
        self._schedule_lwbs_check(ctx, encounter_id)

    def _schedule_ed_outcome(self, ctx: Ctx, enc: dict[str, Any], esi: int, since_us: int) -> None:
        cfg = self.ed_cfg["treat_release_los_hours"][str(esi)]
        los_hours = float(
            ctx.keyed("hs.ed.los", enc["encounter_id"]).gamma(cfg["shape"], cfg["scale"])
        )
        ctx.schedule(
            since_us + int(los_hours * 3600 * US),
            PRIORITY_COMPLETION,
            "hs.ed_outcome_due",
            key=enc["encounter_id"],
            payload={"esi": esi},
        )

    def on_ed_outcome_due(self, ctx: Ctx, event: Any) -> None:
        encounter_id = event.key
        enc = ctx.state.meta[ENC].get(encounter_id)
        if enc is None or enc["status"] != "in_ed":
            return
        esi = int(event.payload_dict().get("esi", enc["esi"] or 3))
        gen = ctx.keyed("hs.ed.admit_decision", encounter_id)
        admit_p = self.ed_cfg["admit_probability_by_esi"][str(esi)]
        if enc.get("acute"):
            admit_p = self.params["readmission"].get("admit_probability", 0.7)
        if gen.random() < admit_p:
            # Boarding first (queueing can assign a bed synchronously).
            _emit_adt(
                ctx,
                "admit_decision",
                patient_id=enc["patient_id"],
                encounter_id=encounter_id,
                occurred_us=ctx.now_us,
            )
            enc["status"] = "boarding"
            ctx.transition("encounter", encounter_id, "boarding")
            patient_class = _patient_class_for_esi(ctx, encounter_id, esi)
            self._queue_bed_request(
                ctx,
                enc,
                patient_class,
                priority=_priority_for_esi(esi),
                is_transfer=False,
            )
            _mark_space_boarding(ctx, enc["facility_id"], encounter_id)
        else:
            _emit_adt(
                ctx,
                "discharged",
                patient_id=enc["patient_id"],
                encounter_id=encounter_id,
                occurred_us=ctx.now_us,
                event_code="A03",
                from_department=enc["department_id"],
            )
            enc["status"] = "discharged"
            enc["occurred_to_us"] = ctx.now_us
            enc["disposition"] = "home" if esi >= 3 else "clinic"
            ctx.transition("encounter", encounter_id, "discharged")
            _emit_encounter_image(ctx, enc, ctx.now_us)
            _release_ed_space(ctx, enc["facility_id"], encounter_id)
            del ctx.state.meta[ENC][encounter_id]

    # ------------------------------------------------------------------
    # Bed requests and assignment (M3-4)

    def _queue_bed_request(
        self,
        ctx: Ctx,
        enc: dict[str, Any],
        patient_class: str,
        *,
        priority: int,
        is_transfer: bool = False,
        target_department_id: str | None = None,
    ) -> str:
        bed_request_id = _alloc(ctx, "bed_request").next_id()
        target = target_department_id or _primary_department(ctx, enc["facility_id"], patient_class)
        now_us = ctx.now_us
        ctx.track("bed_request", bed_request_id)
        request = {
            "bed_request_id": bed_request_id,
            "encounter_id": enc["encounter_id"],
            "patient_class": patient_class,
            "target_department_id": target,
            "priority": priority,
            "requested_us": now_us,
            "is_transfer": is_transfer,
            "upd_us": now_us,  # last emitted source_updated_at (strictly increasing per PK)
        }
        ctx.state.meta[BED_QUEUE].append(request)
        ctx.emit(
            "bed_request",
            {
                "bed_request_id": bed_request_id,
                "encounter_id": enc["encounter_id"],
                "patient_class": patient_class,
                "target_department_id": target,
                "priority": priority,
                "requested_at": _dt(now_us),
                "assigned_at": None,
                "bed_id": None,
                "assigned_department_id": None,
                "cancelled_at": None,
                "cancel_reason": None,
                "status": "queued",
                "source_created_at": _dt(now_us),
                "source_updated_at": _dt(now_us),
            },
        )
        _emit_adt(
            ctx,
            "transfer_requested" if is_transfer else "bed_requested",
            patient_id=enc["patient_id"],
            encounter_id=enc["encounter_id"],
            occurred_us=now_us,
            to_department=target,
        )
        self.try_assign_beds(ctx)
        return bed_request_id

    def try_assign_beds(self, ctx: Ctx) -> None:
        """FIFO within priority; compatible, clean, staffed beds only."""
        queue: list[dict[str, Any]] = ctx.state.meta[BED_QUEUE]
        if not queue:
            return
        staffed = ctx.state.meta[STAFFED]
        queue.sort(key=lambda r: (r["priority"], r["requested_us"]))
        remaining: list[dict[str, Any]] = []
        for request in queue:
            enc = ctx.state.meta[ENC].get(request["encounter_id"])
            if enc is None:
                continue
            wait_hours = (ctx.now_us - request["requested_us"]) / 3.6e9
            overflow_ok = wait_hours >= self.ip_cfg["overflow_threshold_hours"]
            bed = _find_bed(ctx, staffed, request["patient_class"], overflow_ok)
            if bed is None:
                remaining.append(request)
                continue
            self._assign_bed(ctx, enc, request, bed)
        ctx.state.meta[BED_QUEUE] = remaining

    def _assign_bed(
        self, ctx: Ctx, enc: dict[str, Any], request: dict[str, Any], bed: dict[str, Any]
    ) -> None:
        encounter_id = enc["encounter_id"]
        now_us = ctx.now_us
        bed_id = bed["bed_id"]
        department_id = bed["department_id"]
        is_transfer = bool(request["is_transfer"])
        if is_transfer:
            old_bed_id = enc["bed_id"]
            old_department = enc["department_id"]
            _emit_adt(
                ctx,
                "transferred",
                patient_id=enc["patient_id"],
                encounter_id=encounter_id,
                occurred_us=now_us,
                event_code="A02",
                from_department=old_department,
                to_department=department_id,
                bed_id=bed_id,
            )
            if old_bed_id:
                _release_bed(ctx, old_bed_id, dirty=True)
                _close_bed_assignment(ctx, encounter_id, old_bed_id, now_us)
        else:
            _emit_adt(
                ctx,
                "admitted",
                patient_id=enc["patient_id"],
                encounter_id=encounter_id,
                occurred_us=now_us,
                event_code="A01",
                to_department=department_id,
                bed_id=bed_id,
            )
            _release_ed_space(ctx, enc["facility_id"], encounter_id)
        _mark_bed(ctx, bed_id, "occupied", "admission")
        bed["encounter_id"] = encounter_id
        bed_assignment_id = _alloc(ctx, "bed_assignment").next_id()
        now = _dt(now_us)
        ctx.emit(
            "bed_assignment",
            {
                "bed_assignment_id": bed_assignment_id,
                "encounter_id": encounter_id,
                "patient_id": enc["patient_id"],
                "bed_id": bed_id,
                "department_id": department_id,
                "start_at": now,
                "end_at": None,
                "source_created_at": now,
                "source_updated_at": now,
            },
        )
        ctx.state.meta.setdefault("assignment", {})[f"{encounter_id}:{bed_id}"] = {
            "id": bed_assignment_id,
            "start_us": now_us,
            "patient_id": enc["patient_id"],
            "department_id": department_id,
        }
        _emit_request_assigned(ctx, request, bed, department_id, now_us)
        enc["status"] = "admitted"
        enc["department_id"] = department_id
        enc["bed_id"] = bed_id
        enc["admitted_us"] = now_us
        if not is_transfer:
            ctx.transition("encounter", encounter_id, "admitted")
        _emit_encounter_image(ctx, enc, now_us)
        _emit_encounter_diagnosis(ctx, enc, now_us)
        if not is_transfer:
            self._open_discharge_plan(ctx, enc, department_id)

    # ------------------------------------------------------------------
    # Discharge coordination (M3-5)

    def _open_discharge_plan(self, ctx: Ctx, enc: dict[str, Any], department_id: str) -> None:
        now_us = ctx.now_us
        dept = ctx.state.meta["departments"][department_id]
        unit_type = dept["unit_type"]
        los_hours = _draw_los(ctx, enc["encounter_id"], unit_type)
        plan_id = _alloc(ctx, "discharge_plan").next_id()
        ctx.track("discharge_plan", plan_id)
        med_ready_us = now_us + int(los_hours * 3600 * US)
        edd = (_dt(now_us + int(los_hours * 1.1 * 3600 * US))).date()
        now = _dt(now_us)
        enc["los_draw_hours"] = los_hours
        enc["med_ready_us"] = med_ready_us
        enc["disposition"] = _draw_disposition(ctx, enc["encounter_id"])
        enc["service_line_id"] = dept["service_line_id"]
        ctx.state.meta[PLANS][enc["encounter_id"]] = {
            "plan_id": plan_id,
            "encounter_id": enc["encounter_id"],
            "edd": edd.isoformat(),
            "med_ready_us": med_ready_us,
            "order_us": 0,
            "status": "open",
            "barrier_ids": [],
            "created_us": now_us,  # original creation instant (source_created_at)
            "upd_us": now_us,  # last emitted source_updated_at
        }
        ctx.emit(
            "discharge_plan",
            {
                "discharge_plan_id": plan_id,
                "encounter_id": enc["encounter_id"],
                "created_at": now,
                "expected_discharge_date": edd,
                "medically_ready_at": None,
                "discharge_order_at": None,
                "discharged_at": None,
                "status": "open",
                "source_created_at": now,
                "source_updated_at": now,
            },
        )
        ctx.emit(
            "latent/los_draw",
            {"encounter_id": enc["encounter_id"], "los_draw_hours": round(los_hours, 3)},
        )
        if unit_type == "icu":
            gen = ctx.keyed("hs.ip.transfer", enc["encounter_id"])
            if gen.random() < self.ip_cfg["icu_transfer_share"]:
                icu_component = los_hours * self.ip_cfg["icu_los_share"]
                ctx.schedule(
                    now_us + int(icu_component * 3600 * US),
                    PRIORITY_COMPLETION,
                    "hs.transfer_due",
                    key=enc["encounter_id"],
                )
        ctx.schedule(
            med_ready_us,
            PRIORITY_COMPLETION,
            "hs.medically_ready",
            key=enc["encounter_id"],
        )

    def on_transfer_due(self, ctx: Ctx, event: Any) -> None:
        enc = ctx.state.meta[ENC].get(event.key)
        if enc is None or enc["status"] != "admitted":
            return
        if _scenario_flag(ctx, "transfer_bottleneck"):
            cap = int(self.ip_cfg.get("transfer_cap_per_shift", 2))
            key = f"transfers_{ctx.day.toordinal()}"
            if ctx.state.counters.get(key, 0) >= cap:
                ctx.schedule(
                    ctx.now_us + 6 * 3600 * US,
                    PRIORITY_COMPLETION,
                    "hs.transfer_due",
                    key=event.key,
                )
                return
            ctx.state.counters[key] = ctx.state.counters.get(key, 0) + 1
        patient_class = (
            "stepdown" if ctx.keyed("hs.ip.xfer_class", event.key).random() < 0.6 else "medsurg"
        )
        self._queue_bed_request(ctx, enc, patient_class, priority=2, is_transfer=True)

    def on_medically_ready(self, ctx: Ctx, event: Any) -> None:
        enc = ctx.state.meta[ENC].get(event.key)
        if enc is None or enc["status"] != "admitted":
            return
        now_us = ctx.now_us
        _emit_adt(
            ctx,
            "medically_ready",
            patient_id=enc["patient_id"],
            encounter_id=enc["encounter_id"],
            occurred_us=now_us,
        )
        plan = ctx.state.meta[PLANS].get(enc["encounter_id"])
        if plan is None:
            return
        plan["med_ready_us"] = now_us
        plan["status"] = "barriers_open"
        _emit_plan_image(ctx, plan, now_us, status="barriers_open", medically_ready=True)
        enc["status"] = "medically_ready"
        ctx.transition("encounter", enc["encounter_id"], "medically_ready")
        disposition = enc["disposition"] or "home"
        barriers = _draw_barriers(ctx, enc["encounter_id"], disposition)
        if not barriers:
            self._order_discharge(ctx, enc, plan, now_us)
            return
        plan["barrier_ids"] = [b[0] for b in barriers]
        for barrier_id, barrier_type, hours in barriers:
            ctx.state.meta[BARRIERS][barrier_id] = {
                "barrier_id": barrier_id,
                "plan_id": plan["plan_id"],
                "barrier_type": barrier_type,
                "owner": _BARRIER_OWNER[barrier_type],
                "opened_us": now_us,
                "resolved_us": 0,
            }
            _emit_barrier_image(ctx, barrier_id, now_us, resolved=False)
            ctx.schedule(
                now_us + int(hours * 3600 * US),
                PRIORITY_COMPLETION,
                "hs.barrier_resolved",
                key=barrier_id,
                payload={
                    "plan_id": plan["plan_id"],
                    "encounter_id": enc["encounter_id"],
                },
            )
        if disposition in ("snf", "rehab"):
            referral_id = _alloc(ctx, "post_acute_referral").next_id()
            now = _dt(now_us)
            ctx.emit(
                "post_acute_referral",
                {
                    "post_acute_referral_id": referral_id,
                    "discharge_plan_id": plan["plan_id"],
                    "facility_type": disposition,
                    "sent_at": now,
                    "accepted_at": None,
                    "declined_at": None,
                    "placed_at": None,
                    "source_created_at": now,
                    "source_updated_at": now,
                },
            )

    def on_barrier_resolved(self, ctx: Ctx, event: Any) -> None:
        payload = event.payload_dict()
        barrier_id = event.key
        plan_id = str(payload["plan_id"])
        encounter_id = str(payload["encounter_id"])
        now_us = ctx.now_us
        barrier = ctx.state.meta[BARRIERS].get(barrier_id)
        if barrier is not None:
            barrier["resolved_us"] = now_us
        _emit_barrier_image(ctx, barrier_id, now_us, resolved=True)
        plan = _plan_by_id(ctx, plan_id)
        if plan is None:
            return
        open_ids = [b for b in plan["barrier_ids"] if b != barrier_id]
        plan["barrier_ids"] = open_ids
        if not open_ids:
            enc = ctx.state.meta[ENC].get(encounter_id)
            if enc is None:
                return
            self._order_discharge(ctx, enc, plan, now_us)

    def _order_discharge(
        self, ctx: Ctx, enc: dict[str, Any], plan: dict[str, Any], now_us: int
    ) -> None:
        _emit_adt(
            ctx,
            "discharge_order",
            patient_id=enc["patient_id"],
            encounter_id=enc["encounter_id"],
            occurred_us=now_us,
        )
        plan["order_us"] = now_us
        plan["status"] = "ordered"
        _emit_plan_image(ctx, plan, now_us, status="ordered", ordered=True)
        enc["status"] = "discharge_ordered"
        ctx.transition("encounter", enc["encounter_id"], "discharge_ordered")
        lag = ctx.keyed("hs.discharge.lag", enc["encounter_id"])
        order_to_depart = float(
            lag.uniform(
                self.ip_cfg["order_to_depart_hours"][0],
                self.ip_cfg["order_to_depart_hours"][1],
            )
        )
        ctx.schedule(
            now_us + int(order_to_depart * 3600 * US),
            PRIORITY_RELEASE,
            "hs.discharge_due",
            key=enc["encounter_id"],
        )

    def on_discharge_due(self, ctx: Ctx, event: Any) -> None:
        encounter_id = event.key
        enc = ctx.state.meta[ENC].get(encounter_id)
        if enc is None or enc["status"] not in (
            "discharge_ordered",
            "medically_ready",
            "admitted",
        ):
            return
        now_us = ctx.now_us
        disposition = enc["disposition"] or "home"
        _emit_adt(
            ctx,
            "discharged",
            patient_id=enc["patient_id"],
            encounter_id=encounter_id,
            occurred_us=now_us,
            event_code="A03",
            from_department=enc["department_id"],
            bed_id=enc["bed_id"],
        )
        enc["status"] = "discharged"
        enc["occurred_to_us"] = now_us
        enc["discharge_dx"] = enc["admit_dx"]
        enc["disposition"] = disposition
        ctx.transition("encounter", encounter_id, "discharged")
        _emit_encounter_image(ctx, enc, now_us)
        plan = ctx.state.meta[PLANS].pop(encounter_id, None)
        if plan is not None:
            _emit_plan_image(ctx, plan, now_us, status="discharged", discharged=True)
        if enc["bed_id"]:
            _release_bed(ctx, enc["bed_id"], dirty=True)
            _close_bed_assignment(ctx, encounter_id, enc["bed_id"], now_us)
            # A fresh dirty bed immediately takes a free EVS slot.
            self._process_evs_queue(ctx)
        self._register_discharge(ctx, enc, now_us, disposition)
        del ctx.state.meta[ENC][encounter_id]
        self.try_assign_beds(ctx)

    def _register_discharge(
        self, ctx: Ctx, enc: dict[str, Any], now_us: int, disposition: str
    ) -> None:
        registry: dict[str, Any] = ctx.state.meta[PATIENTS]
        row = registry.get(enc["patient_id"])
        if row is None:
            return
        row["last_discharge_us"] = now_us
        row["admit_count"] = int(row.get("admit_count", 0)) + 1
        row["dx_group"] = enc["admit_dx"] or "other"
        # Feed the per-facility returnable index (bounded).
        returnable: list[str] = ctx.state.meta.setdefault("returnable", {}).setdefault(
            enc["facility_id"], []
        )
        if enc["patient_id"] not in returnable:
            returnable.append(enc["patient_id"])
            if len(returnable) > 2000:
                del returnable[: len(returnable) - 2000]
        # Feed the per-facility returnable index (bounded).
        returnable: list[str] = ctx.state.meta.setdefault("returnable", {}).setdefault(
            enc["facility_id"], []
        )
        if enc["patient_id"] not in returnable:
            returnable.append(enc["patient_id"])
            if len(returnable) > 2000:
                del returnable[: len(returnable) - 2000]
        gen = ctx.keyed("hs.readmit", enc["patient_id"], enc["encounter_id"])
        hazard = self.params["readmission"]["base_hazard_30d"]
        hazard *= self.params["readmission"].get("dx_multipliers", {}).get(row["dx_group"], 1.0)
        hazard *= (
            self.params["readmission"].get("disposition_multipliers", {}).get(disposition, 1.0)
        )
        if enc["discharged_early"]:
            hazard *= self.params["readmission"]["early_multiplier"]
        hazard *= _scenario_mult(ctx, "seasonal_surge")
        if gen.random() < min(hazard, 0.9):
            lag_days = float(
                gen.gamma(
                    self.params["readmission"]["lag_shape"],
                    self.params["readmission"]["lag_scale_days"],
                )
            )
            lag_days = max(0.25, lag_days)
            target_day = ctx.day + timedelta(days=int(lag_days))
            target_us = to_us(ctx.local_dt(target_day, time(12, 0)))
            ctx.schedule(
                target_us,
                PRIORITY_ARRIVAL,
                "hs.returning_arrival",
                key=enc["patient_id"],
            )

    def on_returning_arrival(self, ctx: Ctx, event: Any) -> None:
        """A readmission/revisit: existing patient, fresh ED arrival.

        Hazard-driven returners present acutely (sicker ESI mix, high admit
        probability): a 30-day readmission is an inpatient return, not a
        random ED re-roll (SPEC Q8).
        """
        patient_id = event.key
        patient = ctx.state.meta[PATIENTS].get(patient_id)
        if patient is None:
            return
        facility_id = patient.get("home_facility_id") or patient.get("facility", "")
        if not facility_id:
            return
        ed_dept_id = ctx.state.meta["ed_departments"][facility_id]
        self._register_arrival(
            ctx,
            facility_id,
            ed_dept_id,
            arrived_us=ctx.now_us + 60 * US,
            ambulance=False,
            index=event.seq,
            acute=True,
            patient_id=patient_id,
        )

    # ------------------------------------------------------------------
    # EVS / cleaning (M3-7)

    def _process_evs_queue(self, ctx: Ctx) -> None:
        evs: list[dict[str, Any]] = ctx.state.meta[EVS]
        if not evs:
            return
        gen = ctx.keyed("hs.evs.capacity", ctx.day.toordinal())
        mult = 1.0
        if _scenario_flag(ctx, "turnover_delay"):
            for spec in ctx.run.scenarios:
                if spec.kind == "turnover_delay" and spec.active_on(ctx.day):
                    mult = 1.0 - spec.magnitude
        capacity = max(
            0, floor(self._evs_capacity(ctx) * mult) - sum(1 for e in evs if e["in_progress"])
        )
        started = 0
        for request in evs:
            if request["in_progress"] or started >= capacity:
                continue
            bed = ctx.state.meta[BEDS].get(request["bed_id"])
            if bed is None:
                continue
            isolation = bool(bed.get("isolation", False))
            minutes = (
                self.params["evs"]["clean_minutes_isolation"]
                if isolation
                else self.params["evs"]["clean_minutes"]
            )
            duration = float(gen.uniform(minutes * 0.7, minutes * 1.4))
            request["in_progress"] = True
            request["started_us"] = ctx.now_us
            _mark_bed(ctx, request["bed_id"], "cleaning", "evs_start")
            ctx.schedule(
                ctx.now_us + int(duration * 60 * US),
                PRIORITY_RELEASE,
                "hs.cleaning_done",
                key=request["cleaning_request_id"],
                payload={"bed_id": request["bed_id"]},
            )
            started += 1

    def _evs_capacity(self, ctx: Ctx) -> int:
        return int(self.params["workforce"].get("evs_staff_per_facility", 4)) * len(
            ctx.state.meta["facilities"]
        )

    def on_cleaning_done(self, ctx: Ctx, event: Any) -> None:
        payload = event.payload_dict()
        bed_id = str(payload["bed_id"])
        if bed_id in ctx.state.meta[BEDS]:
            _mark_bed(ctx, bed_id, "available", "cleaning_complete")
        cleaning_request_id = event.key
        for request in ctx.state.meta[EVS]:
            if request["cleaning_request_id"] == cleaning_request_id:
                ctx.state.meta[EVS].remove(request)
                _emit_cleaning_image(ctx, request, ctx.now_us, completed=True)
                break
        # A freed EVS slot immediately picks up the next dirty bed: EVS works
        # continuously, not once per day (discharges ~80/day vs 12 slots).
        self._process_evs_queue(ctx)
        self.try_assign_beds(ctx)

    # ------------------------------------------------------------------
    # Electives (M3-8)

    def _book_electives(self, ctx: Ctx) -> None:
        mult = _scenario_mult(ctx, "elective_schedule_change")
        base = self.params["electives"]["bookings_per_day"]
        gen = ctx.keyed("hs.elective.count", ctx.day.toordinal())
        count = int(gen.poisson(base * mult * _holiday_or_weekend_factor(ctx)))
        if count == 0:
            return
        facilities = list(ctx.state.meta["facilities"].keys())
        weights = self.params["electives"]["service_weights"]
        for i in range(count):
            book_gen = ctx.keyed("hs.elective.book", ctx.day.toordinal(), i)
            facility_id = facilities[int(book_gen.integers(len(facilities)))]
            lead = int(
                book_gen.integers(
                    self.params["electives"]["lead_days"][0],
                    self.params["electives"]["lead_days"][1] + 1,
                )
            )
            case_date = ctx.day + timedelta(days=lead)
            service_line_id = _weighted_pick(book_gen, list(weights), [weights[k] for k in weights])
            patient = self.population.new_patient(ctx, facility_id)
            ctx.emit("patient", patient)
            elective_case_id = _alloc(ctx, "elective_case").next_id()
            los_class = _weighted_pick(book_gen, ["short", "medium", "long"], [0.5, 0.35, 0.15])
            now_us = ctx.now_us
            now = _dt(now_us)
            ctx.state.meta[ELECTIVES][elective_case_id] = {
                "case_id": elective_case_id,
                "patient_id": patient["patient_id"],
                "facility_id": facility_id,
                "service_line_id": service_line_id,
                "case_date": case_date.isoformat(),
                "los_class": los_class,
                "status": "scheduled",
            }
            ctx.emit(
                "elective_case",
                {
                    "elective_case_id": elective_case_id,
                    "patient_id": patient["patient_id"],
                    "facility_id": facility_id,
                    "service_line_id": service_line_id,
                    "case_date": case_date,
                    "expected_los_class": los_class,
                    "status": "scheduled",
                    "booked_at": now,
                    "cancelled_at": None,
                    "rebooked_case_id": None,
                    "source_created_at": now,
                    "source_updated_at": now,
                },
            )

    def _run_elective_cases(self, ctx: Ctx) -> None:
        today_iso = ctx.day.isoformat()
        due = [
            (case_id, case)
            for case_id, case in ctx.state.meta[ELECTIVES].items()
            if case["case_date"] == today_iso and case["status"] == "scheduled"
        ]
        if not due:
            return
        cut_gen = ctx.keyed("hs.elective.day", ctx.day.toordinal())
        occurred_us = ctx.at_local(7, 30)
        for case_id, case in due:
            if cut_gen.random() < self.params["electives"]["patient_cancel_rate"]:
                self._cancel_elective(ctx, case_id, case, "cancelled_patient")
                continue
            # Surgical electives recover in periop beds (their primary unit),
            # so they do not compete with the saturated medsurg pool.
            bed = _find_bed(ctx, ctx.state.meta[STAFFED], "periop", overflow_ok=True)
            if bed is None:
                self._cancel_elective(ctx, case_id, case, "cancelled_no_bed")
                continue
            patient_id = case["patient_id"]
            encounter_id = _alloc(ctx, "encounter").next_id()
            ctx.track("encounter", encounter_id)
            dx = _draw_dx(ctx, encounter_id)
            _emit_adt(
                ctx,
                "registered",
                patient_id=patient_id,
                encounter_id=encounter_id,
                occurred_us=occurred_us,
                event_code="A04",
                to_department=bed["department_id"],
            )
            enc = _new_encounter_store(
                ctx,
                encounter_id=encounter_id,
                patient_id=patient_id,
                facility_id=case["facility_id"],
                encounter_class="elective_surgical",
                department_id=bed["department_id"],
                arrival_mode="scheduled",
                admit_dx=dx,
                registered_us=occurred_us,
            )
            ctx.transition("encounter", encounter_id, "elective_scheduled")
            now = _dt(occurred_us)
            ctx.emit(
                "encounter",
                {
                    "encounter_id": encounter_id,
                    "patient_id": patient_id,
                    "facility_id": case["facility_id"],
                    "department_id": bed["department_id"],
                    "encounter_class": "elective_surgical",
                    "arrival_mode": "scheduled",
                    "esi_level": None,
                    "admit_dx": dx,
                    "discharge_dx": "",
                    "discharge_disposition": None,
                    "occurred_from": now,
                    "occurred_to": None,
                    "status": "registered",
                    "source_created_at": now,
                    "source_updated_at": now,
                },
            )
            request = {
                "bed_request_id": _alloc(ctx, "bed_request").next_id(),
                "encounter_id": encounter_id,
                "patient_class": "periop",
                "target_department_id": bed["department_id"],
                "priority": 1,
                "requested_us": occurred_us,
                "is_transfer": False,
            }
            ctx.track("bed_request", request["bed_request_id"])
            _emit_adt(
                ctx,
                "bed_requested",
                patient_id=patient_id,
                encounter_id=encounter_id,
                occurred_us=occurred_us,
                to_department=bed["department_id"],
            )
            self._assign_bed(ctx, enc, request, bed)
            case["status"] = "completed"
            _emit_elective_image(ctx, case, ctx.now_us, status="completed")
            charge = self.params["charges"]["procedure_by_service"].get(
                case["service_line_id"], 0.0
            )
            if charge:
                _emit_charge(ctx, encounter_id, "procedure", ctx.now_us, charge)

    def _cancel_elective(self, ctx: Ctx, case_id: str, case: dict[str, Any], reason: str) -> None:
        now_us = ctx.now_us
        case["status"] = reason
        if reason == "cancelled_no_bed":
            rebook_gen = ctx.keyed("hs.elective.rebook", case_id)
            rebook_days = int(
                rebook_gen.integers(
                    self.params["electives"]["rebook_days"][0],
                    self.params["electives"]["rebook_days"][1] + 1,
                )
            )
            new_date = ctx.day + timedelta(days=rebook_days)
            elective_case_id = _alloc(ctx, "elective_case").next_id()
            new_case = {
                "case_id": elective_case_id,
                "patient_id": case["patient_id"],
                "facility_id": case["facility_id"],
                "service_line_id": case["service_line_id"],
                "case_date": new_date.isoformat(),
                "los_class": case["los_class"],
                "status": "scheduled",
            }
            ctx.state.meta[ELECTIVES][elective_case_id] = new_case
            _emit_elective_image(ctx, new_case, now_us, status="scheduled")
            # One cancel image, carrying the rebook link.
            _emit_elective_image(
                ctx, case, now_us, status=reason, cancelled=True, rebooked=elective_case_id
            )
        else:
            _emit_elective_image(ctx, case, now_us, status=reason, cancelled=True)

    # ------------------------------------------------------------------
    # Workforce: callouts, fills, attendance, capacity (M3-6)

    def _process_callouts(self, ctx: Ctx) -> None:
        today_iso = ctx.day.isoformat()
        rows = [r for r in ctx.state.meta[ROSTER] if r["shift_date"] == today_iso]
        if not rows:
            return
        mult = _scenario_mult(ctx, "staffing_absence_wave")
        base = self.params["workforce"]["callout_probability"] * mult
        worked: list[dict[str, Any]] = ctx.state.meta[WORKED]
        for row in rows:
            gen = ctx.keyed("hs.callout", row["planned_shift_id"])
            called_out = gen.random() < base
            fill = None
            if called_out:
                fill = self._fill_shift(ctx, row, gen)
                _emit_attendance(ctx, row, "callout", row["start_us"], None)
            if fill is None:
                worked.append(
                    {
                        "planned_shift_id": row["planned_shift_id"],
                        "employee_id": row["employee_id"],
                        "department_id": row["department_id"],
                        "role": row["role"],
                        "shift_type": row["shift_type"],
                        "employment_type": ctx.state.meta["employee_type"].get(
                            row["employee_id"], "staff"
                        ),
                        "hours": 12.0,
                        "ot_hours": 0.0,
                        "agency": False,
                    }
                )
                _emit_attendance(ctx, row, "clock_in", row["start_us"], None)
                if row["shift_type"] == "day":
                    _emit_attendance(ctx, row, "clock_out", row["end_us"], 12.0, row["employee_id"])
                else:
                    ctx.schedule(
                        row["end_us"],
                        PRIORITY_RELEASE,
                        "hs.night_shift_end",
                        key=row["planned_shift_id"],
                        payload={
                            "employee_id": row["employee_id"],
                            "department_id": row["department_id"],
                            "role": row["role"],
                            "employment_type": ctx.state.meta["employee_type"].get(
                                row["employee_id"], "staff"
                            ),
                            "hours": 12.0,
                            "ot_hours": 0.0,
                            "agency": False,
                        },
                    )
            else:
                worked.append(fill)
                _emit_attendance(
                    ctx,
                    row,
                    "float_reassigned"
                    if fill["employment_type"] == "float"
                    else "overtime_extension",
                    row["start_us"],
                    None,
                    fill["employee_id"],
                )
                _emit_attendance(ctx, row, "clock_in", row["start_us"], None, fill["employee_id"])
                if row["shift_type"] == "day":
                    _emit_attendance(
                        ctx, row, "clock_out", row["end_us"], 12.0, fill["employee_id"]
                    )
                else:
                    ctx.schedule(
                        row["end_us"],
                        PRIORITY_RELEASE,
                        "hs.night_shift_end",
                        key=row["planned_shift_id"],
                        payload={
                            "employee_id": fill["employee_id"],
                            "department_id": row["department_id"],
                            "role": "registered_nurse",
                            "employment_type": fill["employment_type"],
                            "hours": 12.0,
                            "ot_hours": fill.get("ot_hours", 0.0),
                            "agency": fill.get("agency", False),
                        },
                    )
        self._recompute_staffed_beds(ctx)

    def _fill_shift(self, ctx: Ctx, row: dict[str, Any], gen: Any) -> dict[str, Any] | None:
        """Fill order: float -> overtime -> agency -> unfilled (M3-6 rule 6)."""
        dept = ctx.state.meta["departments"][row["department_id"]]
        float_pool = ctx.state.meta["float_by_unit"].get(dept["unit_type"], [])
        if float_pool:
            pick = float_pool[int(gen.integers(len(float_pool)))]
            _emit_fill(ctx, row, "float", pick["employee_id"], ctx.now_us)
            return {
                "planned_shift_id": row["planned_shift_id"],
                "employee_id": pick["employee_id"],
                "department_id": row["department_id"],
                "role": "registered_nurse",
                "shift_type": row["shift_type"],
                "employment_type": "float",
                "hours": 12.0,
                "ot_hours": 0.0,
                "agency": False,
            }
        cap = self.params["workforce"]["overtime"]["weekly_cap_hours"]
        week_start = ctx.day - timedelta(days=ctx.day.weekday())
        ot_key = f"{row['employee_id']}|{week_start.isoformat()}"
        used = float(ctx.state.meta[OT_WEEK].get(ot_key, 0.0))
        remaining = cap - used
        if (
            remaining >= 4
            and gen.random() < self.params["workforce"]["overtime"]["acceptance_probability"]
        ):
            ot = min(12.0, remaining)
            ctx.state.meta[OT_WEEK][ot_key] = used + ot
            _emit_fill(ctx, row, "overtime", row["employee_id"], ctx.now_us)
            return {
                "planned_shift_id": row["planned_shift_id"],
                "employee_id": row["employee_id"],
                "department_id": row["department_id"],
                "role": "registered_nurse",
                "shift_type": row["shift_type"],
                "employment_type": "staff",
                "hours": 12.0 - ot,
                "ot_hours": ot,
                "agency": False,
            }
        if gen.random() < self.params["workforce"]["agency"]["availability"]:
            agency_id = f"HEMP_A{int(gen.integers(90000, 99999)):08d}"
            _emit_fill(ctx, row, "agency", agency_id, ctx.now_us)
            return {
                "planned_shift_id": row["planned_shift_id"],
                "employee_id": agency_id,
                "department_id": row["department_id"],
                "role": "registered_nurse",
                "shift_type": row["shift_type"],
                "employment_type": "agency",
                "hours": 12.0,
                "ot_hours": 0.0,
                "agency": True,
            }
        _emit_fill(ctx, row, "unfilled", None, ctx.now_us)
        return None

    def _recompute_staffed_beds(self, ctx: Ctx) -> None:
        """staffed_beds = min(open beds, RN on day shift x patients_per_RN)."""
        worked: list[dict[str, Any]] = ctx.state.meta[WORKED]
        rn_by_dept: dict[str, int] = {}
        for row in worked:
            if row["shift_type"] == "day":
                rn_by_dept[row["department_id"]] = rn_by_dept.get(row["department_id"], 0) + 1
        staffed: dict[str, int] = {}
        for dept_id, dept in ctx.state.meta["departments"].items():
            beds = ctx.state.meta["department_beds"].get(dept_id, 0)
            blocked = ctx.state.counters.get(f"blocked_{dept_id}", 0)
            open_beds = max(0, beds - blocked)
            rn_on = rn_by_dept.get(dept_id, 0)
            staffed[dept_id] = min(open_beds, floor(rn_on * dept["per_rn"])) if rn_on else 0
        ctx.state.meta[STAFFED] = staffed

    def on_night_shift_end(self, ctx: Ctx, event: Any) -> None:
        """Night-shift completion posts on the day it ends (M3-10)."""
        payload = event.payload_dict()
        row = {"planned_shift_id": event.key, **{k: v for k, v in payload.items()}}
        _emit_attendance(ctx, row, "clock_out", ctx.now_us, float(payload.get("hours", 12.0)))
        wages = self.params["workforce"]["wage_rates"]
        base_rate = float(wages.get("registered_nurse", 52.0))
        ot_mult = self.params["workforce"]["overtime"]["multiplier"]
        agency_mult = self.params["workforce"]["agency"]["premium_multiplier"]
        hours = float(payload.get("hours", 12.0))
        ot_hours = float(payload.get("ot_hours", 0.0))
        if payload.get("agency"):
            cost = round(hours * base_rate * agency_mult, 2)
            _emit_cost(ctx, row, "agency", hours, base_rate * agency_mult, cost, ctx.now_us)
        elif ot_hours > 0:
            regular = round((hours - ot_hours) * base_rate, 2)
            _emit_cost(ctx, row, "regular", hours - ot_hours, base_rate, regular, ctx.now_us)
            ot_cost = round(ot_hours * base_rate * ot_mult, 2)
            _emit_cost(ctx, row, "overtime", ot_hours, base_rate * ot_mult, ot_cost, ctx.now_us)
        else:
            cost = round(hours * base_rate, 2)
            _emit_cost(ctx, row, "regular", hours, base_rate, cost, ctx.now_us)
        # The worked row has served its purpose (cost posted, clocked out).
        ctx.state.meta[WORKED] = [
            r for r in ctx.state.meta[WORKED] if r["planned_shift_id"] != event.key
        ]

    # ------------------------------------------------------------------
    # Capacity snapshots and charges (M3-6 AC, M3-10)

    def _schedule_capacity_snapshots(self, ctx: Ctx) -> None:
        for hour in (7, 19):
            ctx.schedule(
                ctx.at_local(hour, 0),
                PRIORITY_SNAPSHOT,
                "hs.capacity_snapshot",
                key=f"{ctx.day.isoformat()}T{hour}",
                payload={"shift_type": "day" if hour == 7 else "night"},
            )

    def on_capacity_snapshot(self, ctx: Ctx, event: Any) -> None:
        payload = event.payload_dict()
        shift_type = str(payload["shift_type"])
        beds: dict[str, Any] = ctx.state.meta[BEDS]
        for dept_id, dept in ctx.state.meta["departments"].items():
            dept_beds = [b for b in beds.values() if b["department_id"] == dept_id]
            occupied = sum(1 for b in dept_beds if b["status"] == "occupied")
            blocked = sum(1 for b in dept_beds if b["status"] == "blocked_maintenance")
            dirty = sum(1 for b in dept_beds if b["status"] in ("dirty", "cleaning"))
            physical = ctx.state.meta["department_beds"].get(dept_id, 0)
            staffed = ctx.state.meta[STAFFED].get(dept_id, 0)
            available = max(0, min(staffed, physical) - occupied - blocked - dirty)
            queue_len = sum(
                1 for r in ctx.state.meta[BED_QUEUE] if r["target_department_id"] == dept_id
            )
            ctx.emit(
                "capacity_snapshot",
                {
                    "capacity_snapshot_id": _alloc(ctx, "capacity_snapshot").next_id(),
                    "facility_id": dept["facility_id"],
                    "department_id": dept_id,
                    "shift_date": ctx.day,
                    "shift_type": shift_type,
                    "physical_beds": physical,
                    "licensed_beds": dept["licensed_beds"],
                    "staffed_beds": staffed,
                    "occupied_beds": occupied,
                    "blocked_beds": blocked,
                    "dirty_beds": dirty,
                    "available_beds": available,
                    "queue_length": queue_len,
                    "over_capacity": occupied > staffed,
                    "occurred_at": ctx.now,
                    "recorded_at": ctx.now,
                },
            )

    def on_day_end(self, ctx: Ctx) -> None:
        self._post_room_charges(ctx)
        self._post_shift_costs(ctx)

    def _post_room_charges(self, ctx: Ctx) -> None:
        """Room and board per occupied bed-day (M3-10)."""
        rates = self.params["charges"]["room_board_daily"]
        now_us = ctx.at_local(23, 59)
        for bed in ctx.state.meta[BEDS].values():
            if bed["status"] != "occupied" or not bed.get("encounter_id"):
                continue
            rate = float(rates.get(bed["bed_type"], 2200.0))
            _emit_charge(ctx, bed["encounter_id"], "room_board", now_us, rate, bed["bed_type"])

    def _post_shift_costs(self, ctx: Ctx) -> None:
        """Day-shift staffing costs post at day end; night posts at its end."""
        wages = self.params["workforce"]["wage_rates"]
        base_rate = float(wages.get("registered_nurse", 52.0))
        ot_mult = self.params["workforce"]["overtime"]["multiplier"]
        agency_mult = self.params["workforce"]["agency"]["premium_multiplier"]
        now_us = ctx.at_local(23, 59)
        day_rows = [r for r in ctx.state.meta[WORKED] if r["shift_type"] == "day"]
        for row in day_rows:
            hours = float(row["hours"] or 0.0)
            ot_hours = float(row["ot_hours"] or 0.0)
            if row["agency"]:
                cost = round(hours * base_rate * agency_mult, 2)
                _emit_cost(ctx, row, "agency", hours, base_rate * agency_mult, cost, now_us)
            elif ot_hours > 0:
                regular = round(hours * base_rate, 2)
                _emit_cost(ctx, row, "regular", hours, base_rate, regular, now_us)
                ot_cost = round(ot_hours * base_rate * ot_mult, 2)
                _emit_cost(ctx, row, "overtime", ot_hours, base_rate * ot_mult, ot_cost, now_us)
            else:
                cost = round(hours * base_rate, 2)
                _emit_cost(ctx, row, "regular", hours, base_rate, cost, now_us)
        # Night shifts post via their hs.night_shift_end events; clear the day.
        ctx.state.meta[WORKED] = [r for r in ctx.state.meta[WORKED] if r["shift_type"] != "day"]


# ---------------------------------------------------------------------------
# Module-level state helpers (dict stores)


def _draw_los(ctx: Ctx, encounter_id: str, unit_type: str) -> float:
    cfg = ctx.model_params["inpatient"]["los_hours"][unit_type]
    gen = ctx.keyed("hs.ip.los", encounter_id)
    raw = float(gen.gamma(cfg["shape"], cfg["scale"]))
    # Anchor the stay's end to a daytime discharge window: real discharge
    # waves land late morning to afternoon, which is what creates ED
    # boarding pressure at the morning admission peak (§6.H.4 boarding band).
    days = raw // 24.0
    remainder = raw - days * 24.0
    anchored = days * 24.0 + 9.0 + (remainder / 24.0) * 8.0
    return max(anchored, 12.0)


def _draw_disposition(ctx: Ctx, encounter_id: str) -> str:
    mix = ctx.model_params["inpatient"]["disposition_mix"]
    gen = ctx.keyed("hs.ip.disposition", encounter_id)
    return _weighted_pick(gen, list(mix), [mix[k] for k in mix])


_BARRIER_OWNER = {
    "snf_placement": "case_manager",
    "home_health_setup": "case_manager",
    "transport": "nursing",
    "med_rec": "pharmacy",
    "family_meeting": "social_work",
    "insurance_auth": "case_manager",
    "pending_test": "physician",
}


def _draw_barriers(ctx: Ctx, encounter_id: str, disposition: str) -> list[tuple[str, str, float]]:
    """Barrier (id, type, resolution hours) drawn by disposition (M3-5)."""
    cfg = ctx.model_params["barriers"]
    types = cfg["by_disposition"].get(disposition, [])
    if not types:
        return []
    gen = ctx.keyed("hs.barriers", encounter_id)
    out: list[tuple[str, str, float]] = []
    for barrier_type in types:
        if gen.random() > cfg["probability"]:
            continue
        dist = cfg["resolution_hours"][barrier_type]
        delay_mult = 1.0
        for spec in ctx.run.scenarios:
            if spec.kind == "discharge_delay_increase" and spec.active_on(ctx.day):
                delay_mult = 1.0 + spec.magnitude
        hours = float(gen.gamma(dist["shape"], dist["scale"])) * delay_mult
        barrier_id = IdAllocator(
            ctx.state.counters, "discharge_barrier", ID_PREFIXES["discharge_barrier"]
        ).next_id()
        out.append((barrier_id, barrier_type, hours))
    return out


def _patient_class_for_esi(ctx: Ctx, encounter_id: str, esi: int) -> str:
    gen = ctx.keyed("hs.ip.class", encounter_id)
    if esi <= 2:
        return "icu" if gen.random() < 0.52 else "stepdown"
    if esi == 3:
        return "telemetry" if gen.random() < 0.4 else "medsurg"
    return "medsurg"


def _priority_for_esi(esi: int) -> int:
    return 1 if esi <= 2 else (2 if esi == 3 else 3)


def _primary_department(ctx: Ctx, facility_id: str, patient_class: str) -> str:
    for dept_id, dept in ctx.state.meta["departments"].items():
        if dept["facility_id"] == facility_id and dept["unit_type"] == patient_class:
            return dept_id
    for dept_id, dept in ctx.state.meta["departments"].items():
        if dept["facility_id"] == facility_id and dept["unit_type"] == "medsurg":
            return dept_id
    return next(iter(ctx.state.meta["departments"]))


def _mark_bed(ctx: Ctx, bed_id: str, status: str, reason: str) -> None:
    """Central bed-status transition: store, index, machine and event.

    ``avail_by_type`` (available beds per bed type) and ``occupied_by_dept``
    are maintained incrementally so bed search is O(available) not O(beds).
    """
    bed = ctx.state.meta[BEDS].get(bed_id)
    if bed is None:
        return
    # NOTE: meta round-trips through JSON, so index "sets" are dicts
    # (bed_id -> None), never Python sets.
    avail: dict[str, dict[str, None]] = ctx.state.meta.setdefault("avail_by_type", {})
    occupied: dict[str, int] = ctx.state.meta.setdefault("occupied_by_dept", {})
    old = bed["status"]
    if old == "available":
        avail.setdefault(bed["bed_type"], {}).pop(bed_id, None)
    if old == "occupied":
        dept = bed["department_id"]
        occupied[dept] = max(0, occupied.get(dept, 1) - 1)
    bed["status"] = status
    if status == "occupied":
        dept = bed["department_id"]
        occupied[dept] = occupied.get(dept, 0) + 1
    else:
        bed["encounter_id"] = None
    if status == "available":
        avail.setdefault(bed["bed_type"], {})[bed_id] = None
    ctx.transition("bed", bed_id, status)
    _emit_bed_event(ctx, bed_id, status, reason, ctx.now_us)


def _find_bed(
    ctx: Ctx, staffed: dict[str, int], patient_class: str, overflow_ok: bool
) -> dict[str, Any] | None:
    """The first compatible, clean, staffed, unblocked bed (deterministic)."""
    compat = ctx.state.meta["compatibility"][patient_class]
    avail: dict[str, set[str]] = ctx.state.meta.get("avail_by_type", {})
    occupied: dict[str, int] = ctx.state.meta.get("occupied_by_dept", {})
    beds: dict[str, Any] = ctx.state.meta[BEDS]
    for bed_type, rank in compat:
        if rank > 1 and not overflow_ok:
            continue
        for bed_id in sorted(avail.get(bed_type, {})):
            bed = beds[bed_id]
            if occupied.get(bed["department_id"], 0) < staffed.get(bed["department_id"], 0):
                return bed
    return None


BED_CLOSURE_LEAD_DAYS = 21  # plan visibility before a maintenance window opens


def _closure_holds(ctx: Ctx, bed_id: str) -> bool:
    """True when ``bed_id`` is inside an active maintenance-closure window."""
    today = ctx.day.toordinal()
    for closure in ctx.state.meta.get("bed_closures", {}).values():
        if bed_id in closure["bed_ids"] and closure["start_ord"] <= today <= closure["end_ord"]:
            return True
    return False


def _release_bed(ctx: Ctx, bed_id: str, dirty: bool) -> None:
    bed = ctx.state.meta[BEDS].get(bed_id)
    if bed is None:
        return
    if _closure_holds(ctx, bed_id):
        # In-window discharge of a closed bed: the closure takes the bed
        # straight to blocked maintenance (no EVS cleaning queue entry).
        _mark_bed(ctx, bed_id, "blocked_maintenance", "discharge_to_closure")
        return
    if dirty:
        _mark_bed(ctx, bed_id, "dirty", "discharge")
        cleaning_id = IdAllocator(
            ctx.state.counters, "cleaning_request", ID_PREFIXES["cleaning_request"]
        ).next_id()
        ctx.state.meta[EVS].append(
            {
                "cleaning_request_id": cleaning_id,
                "bed_id": bed_id,
                "isolation": bool(bed.get("isolation", False)),
                "requested_us": ctx.now_us,
                "started_us": 0,
                "in_progress": False,
            }
        )
        now = ctx.now
        ctx.emit(
            "cleaning_request",
            {
                "cleaning_request_id": cleaning_id,
                "bed_id": bed_id,
                "bed_event_id": None,
                "requested_at": now,
                "started_at": None,
                "completed_at": None,
                "evs_employee_id": None,
                "status": "queued",
                "source_created_at": now,
                "source_updated_at": now,
            },
        )
    else:
        _mark_bed(ctx, bed_id, "available", "ed_release")


def _close_bed_assignment(ctx: Ctx, encounter_id: str, bed_id: str, end_us: int) -> None:
    """Emit the same bed_assignment row with its end time (entity image)."""
    assignment = ctx.state.meta.get("assignment", {}).get(f"{encounter_id}:{bed_id}")
    if assignment is None:
        return
    start = _dt(assignment["start_us"])
    end = _dt(end_us)
    ctx.emit(
        "bed_assignment",
        {
            "bed_assignment_id": assignment["id"],
            "encounter_id": encounter_id,
            "patient_id": assignment["patient_id"],
            "bed_id": bed_id,
            "department_id": assignment["department_id"],
            "start_at": start,
            "end_at": end,
            "source_created_at": start,
            "source_updated_at": end,
        },
    )


def _emit_request_assigned(
    ctx: Ctx, request: dict[str, Any], bed: dict[str, Any], department_id: str, now_us: int
) -> None:
    ctx.transition("bed_request", request["bed_request_id"], "assigned")
    # Strictly increase source_updated_at per PK: a request assigned in the same
    # microsecond it was queued would otherwise reuse the insert's version.
    # (Elective requests are born assigned, dated at their scheduled time.)
    prev_us = request.get("upd_us")
    upd_us = max(now_us, request["requested_us"] if prev_us is None else prev_us + 1)
    request["upd_us"] = upd_us
    now = _dt(now_us)
    ctx.emit(
        "bed_request",
        {
            "bed_request_id": request["bed_request_id"],
            "encounter_id": request["encounter_id"],
            "patient_class": request["patient_class"],
            "target_department_id": request["target_department_id"],
            "priority": request["priority"],
            "requested_at": _dt(request["requested_us"]),
            "assigned_at": now,
            "bed_id": bed["bed_id"],
            "assigned_department_id": department_id,
            "cancelled_at": None,
            "cancel_reason": None,
            "status": "assigned",
            "source_created_at": _dt(request["requested_us"]),
            "source_updated_at": _dt(upd_us),
        },
    )


def _emit_bed_event(ctx: Ctx, bed_id: str, status: str, reason: str, occurred_us: int) -> None:
    occurred = _dt(occurred_us)
    ctx.emit(
        "bed_event",
        {
            "bed_event_id": _alloc(ctx, "bed_event").next_id(),
            "bed_id": bed_id,
            "status": status,
            "reason": reason,
            "occurred_at": occurred,
            "recorded_at": occurred + timedelta(minutes=_lag_minutes(ctx, "hs.bed.lag", bed_id)),
        },
    )


def _plan_by_id(ctx: Ctx, plan_id: str) -> dict[str, Any] | None:
    for plan in ctx.state.meta[PLANS].values():
        if plan["plan_id"] == plan_id:
            return plan
    return None


def _emit_plan_image(
    ctx: Ctx,
    plan: dict[str, Any],
    now_us: int,
    *,
    status: str | None = None,
    medically_ready: bool = False,
    ordered: bool = False,
    discharged: bool = False,
) -> None:
    # Strictly increase source_updated_at per PK (bump 1 us on same-instant changes).
    upd_us = max(now_us, plan["upd_us"] + 1)
    plan["upd_us"] = upd_us
    now = _dt(now_us)
    created = _dt(plan["created_us"])
    ctx.emit(
        "discharge_plan",
        {
            "discharge_plan_id": plan["plan_id"],
            "encounter_id": plan["encounter_id"],
            "created_at": created,
            "expected_discharge_date": date.fromisoformat(plan["edd"]),
            "medically_ready_at": _dt(plan["med_ready_us"]) if plan["med_ready_us"] else None,
            "discharge_order_at": _dt(plan["order_us"]) if plan["order_us"] else None,
            "discharged_at": now if discharged else None,
            "status": status or plan["status"],
            "source_created_at": created,
            "source_updated_at": _dt(upd_us),
        },
    )
    del medically_ready, ordered


def _emit_barrier_image(ctx: Ctx, barrier_id: str, now_us: int, *, resolved: bool) -> None:
    barrier = ctx.state.meta[BARRIERS].get(barrier_id)
    if barrier is None:
        return
    now = _dt(now_us)
    opened = _dt(barrier["opened_us"])
    ctx.emit(
        "discharge_barrier",
        {
            "discharge_barrier_id": barrier_id,
            "discharge_plan_id": barrier["plan_id"],
            "barrier_type": barrier["barrier_type"],
            "owner_role": barrier["owner"],
            "opened_at": opened,
            "resolved_at": now if resolved else None,
            "source_created_at": opened,
            "source_updated_at": now,
        },
    )


def _emit_cleaning_image(
    ctx: Ctx, request: dict[str, Any], now_us: int, *, completed: bool
) -> None:
    requested = _dt(request["requested_us"])
    started = _dt(request["started_us"]) if request["started_us"] else None
    now = _dt(now_us)
    gen = ctx.keyed("hs.evs.assignee", request["cleaning_request_id"])
    # Pick a real EVS employee of the bed's facility (emitted on day 0).
    facility_id = ctx.state.meta["beds"][request["bed_id"]]["facility_id"]
    pool = ctx.state.meta["evs_by_facility"][facility_id]
    evs_employee = pool[int(gen.integers(0, len(pool)))]
    ctx.emit(
        "cleaning_request",
        {
            "cleaning_request_id": request["cleaning_request_id"],
            "bed_id": request["bed_id"],
            "bed_event_id": None,
            "requested_at": requested,
            "started_at": started,
            "completed_at": now if completed else None,
            "evs_employee_id": evs_employee if completed else None,
            "status": "completed" if completed else "in_progress",
            "source_created_at": requested,
            "source_updated_at": now,
        },
    )


def _emit_elective_image(
    ctx: Ctx,
    case: dict[str, Any],
    now_us: int,
    *,
    status: str,
    cancelled: bool = False,
    rebooked: str | None = None,
) -> None:
    now = _dt(now_us)
    ctx.emit(
        "elective_case",
        {
            "elective_case_id": case["case_id"],
            "patient_id": case["patient_id"],
            "facility_id": case["facility_id"],
            "service_line_id": case["service_line_id"],
            "case_date": date.fromisoformat(case["case_date"]),
            "expected_los_class": case["los_class"],
            "status": status,
            "booked_at": now,
            "cancelled_at": now if cancelled else None,
            "rebooked_case_id": rebooked,
            "source_created_at": now,
            "source_updated_at": now,
        },
    )


def _free_ed_spaces(ctx: Ctx, facility_id: str) -> int:
    spaces = ctx.state.meta[SPACES].get(facility_id, {})
    total = ctx.state.meta["ed_space_counts"].get(facility_id, 0)
    return max(0, total - len(spaces))


def _take_ed_space(ctx: Ctx, facility_id: str, encounter_id: str, now_us: int) -> str | None:
    free = _free_ed_spaces(ctx, facility_id)
    if free <= 0:
        return None
    spaces = ctx.state.meta[SPACES].setdefault(facility_id, {})
    # Unique ids from a persisted counter: two takes at the same free count
    # must never collide (the dict key would silently drop a held space).
    space_id = f"EDSP_{facility_id[-2:]}_{ctx.state.bump(f'edsp_{facility_id}'):06d}"
    spaces[space_id] = {
        "space_id": space_id,
        "encounter_id": encounter_id,
        "taken_us": now_us,
        "boarding": False,
    }
    return space_id


def _mark_space_boarding(ctx: Ctx, facility_id: str, encounter_id: str) -> None:
    for space in ctx.state.meta[SPACES].get(facility_id, {}).values():
        if space["encounter_id"] == encounter_id:
            space["boarding"] = True


def _release_ed_space(ctx: Ctx, facility_id: str, encounter_id: str) -> None:
    spaces = ctx.state.meta[SPACES].get(facility_id, {})
    for space_id in [sid for sid, s in spaces.items() if s["encounter_id"] == encounter_id]:
        del spaces[space_id]


def _open_bed_queue_len(ctx: Ctx, facility_id: str) -> int:
    ed_dept = ctx.state.meta["ed_departments"].get(facility_id)
    return sum(1 for r in ctx.state.meta[BED_QUEUE] if r["target_department_id"] == ed_dept)


def _emit_fill(
    ctx: Ctx, shift: dict[str, Any], method: str, employee_id: str | None, now_us: int
) -> None:
    now = _dt(now_us)
    ctx.emit(
        "staffing_fill",
        {
            "staffing_fill_id": _alloc(ctx, "staffing_fill").next_id(),
            "planned_shift_id": shift["planned_shift_id"],
            "department_id": shift["department_id"],
            "method": method,
            "fill_employee_id": employee_id,
            "filled_at": now,
            "source_created_at": now,
            "source_updated_at": now,
        },
    )


def _emit_attendance(
    ctx: Ctx,
    shift: dict[str, Any],
    event_type: str,
    occurred_us: int,
    hours: float | None,
    employee_id: str | None = None,
) -> None:
    occurred = _dt(occurred_us)
    ctx.emit(
        "attendance_event",
        {
            "attendance_event_id": _alloc(ctx, "attendance_event").next_id(),
            "planned_shift_id": shift["planned_shift_id"],
            "employee_id": employee_id or shift["employee_id"],
            "event_type": event_type,
            "occurred_at": occurred,
            "recorded_at": occurred
            + timedelta(minutes=_lag_minutes(ctx, "hs.att.lag", event_type)),
            "hours": hours,
            "to_department_id": None,
        },
    )


def _emit_charge(
    ctx: Ctx,
    encounter_id: str | None,
    charge_type: str,
    now_us: int,
    amount: float,
    bed_type: str | None = None,
) -> None:
    if not encounter_id:
        return
    now = _dt(now_us)
    quantity = 1
    unit_cents = to_cents(round(amount, 2)) or 0
    ctx.emit(
        "encounter_charge",
        {
            "encounter_charge_id": _alloc(ctx, "encounter_charge").next_id(),
            "encounter_id": encounter_id,
            "charge_type": charge_type,
            "bed_type": bed_type,
            "service_date": ctx.day,
            "code": f"RB-{bed_type}" if charge_type == "room_board" else "PRC-STD",
            "quantity": quantity,
            "unit_charge": round(amount, 2),
            "unit_charge_cents": unit_cents,
            "total_charge": round(amount, 2),
            # total cents is quantity x unit cents (exact).
            "total_charge_cents": quantity * unit_cents,
            "occurred_at": now,
            "recorded_at": now + timedelta(minutes=_lag_minutes(ctx, "hs.fin.lag", charge_type)),
        },
    )


def _emit_cost(
    ctx: Ctx,
    shift: dict[str, Any],
    cost_type: str,
    hours: float,
    rate: float,
    cost: float,
    now_us: int,
) -> None:
    now = _dt(now_us)
    ctx.emit(
        "staffing_cost",
        {
            "staffing_cost_id": _alloc(ctx, "staffing_cost").next_id(),
            "planned_shift_id": shift["planned_shift_id"],
            "employee_id": shift["employee_id"],
            "department_id": shift["department_id"],
            "cost_type": cost_type,
            "hours": round(hours, 2),
            "rate": round(rate, 4),
            "cost": cost,
            "cost_cents": to_cents(cost),
            "occurred_at": now,
            "recorded_at": now + timedelta(minutes=_lag_minutes(ctx, "hs.fin.lag", cost_type)),
        },
    )
