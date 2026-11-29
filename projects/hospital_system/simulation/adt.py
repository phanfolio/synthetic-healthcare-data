from __future__ import annotations

import warnings
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta

import numpy as np
import simpy

from common.config.models import SimulationPeriod
from common.generators.base import Generator
from common.simulation.seasonality import SeasonalityProfile

from ..config.models import HospitalSystemConfig

# Maximum events per patient (an emergency transfer): arrival, admitted,
# medically_ready, transferred, admitted, medically_ready, discharged = 7.
# One extra lag is drawn as a safety margin.
_MAX_EVENT_LAGS = 8


@dataclass(frozen=True)
class PatientArrival:
    """A fully pre-drawn unit of patient flow.

    Every per-patient random quantity is drawn when the arrival is generated:
    acuity, the transfer decision, the discharge delay, the per-event recording
    lags, the length-of-stay *units*, and the routing rolls. The ``_patient``
    processes therefore draw nothing, and a scenario or turnover change cannot
    reshuffle which patient receives which draw.

    ``dept_id`` and the length-of-stay *values* are finalized by ``_route`` as a
    deterministic function of the pre-drawn rolls/units and the actual (open) bed
    counts, which are only available at ``run()`` time.
    """

    patient_id: str
    arrival_offset_hours: float
    arrival_type: str  # "emergency" | "elective"
    acuity: str  # "low" | "moderate" | "high"
    discharge_delay_hours: float
    event_lag_minutes: tuple[int, ...]
    route_roll: float  # uniform [0, 1) for the first department choice
    route_roll_2: float  # uniform [0, 1) for the transfer department choice
    los_unit: float  # unit gamma for the primary (inpatient) stay
    los_unit_2: float  # unit gamma for the secondary (ED) stay
    # Finalized by _route (deterministic given the rolls/units + bed counts).
    dept_id: str = ""  # first department ("" if diverted before admission)
    transfer: bool = False
    transfer_dept_id: str = ""
    ed_los_hours: float = 0.0
    los_hours: float = 0.0  # primary (inpatient) length of stay
    diverted: bool = False


class AdtSimulation(Generator):
    """Discrete-event simulation of patient flow through hospital beds.

    Patients arrive (emergency + elective), request a bed in a target
    department, queue when it is full, occupy a specific bed, stay for a
    length-of-stay drawn from a department/acuity-dependent distribution, are
    discharged (or transferred to an inpatient unit), and release the bed after
    a turnover delay.

    The simulation clock runs in elapsed hours since the start of the period in
    the period's time zone; wall-clock datetimes are produced only at the
    boundary via :meth:`_dt`, which converts through UTC so daylight-saving
    transitions never produce non-existent local times.
    """

    def __init__(
        self,
        rng: np.random.Generator,
        config: HospitalSystemConfig,
        period: SimulationPeriod,
    ) -> None:
        super().__init__(rng)
        self.config = config
        self.period = period
        self._start_local = datetime.combine(period.start, time.min, tzinfo=period.tz)
        self._start_utc = self._start_local.astimezone(UTC)

        # Run state (S-1): declared here so it is visible to readers/type checkers,
        # rebuilt fresh on each run().
        self.events: list[dict] = []
        self.bed_assignments: list[dict] = []
        self.bed_closures: list[dict] = []
        self.env: simpy.Environment | None = None
        self.bed_stores: dict[str, simpy.Store] = {}
        self._demand_capped_warned = False

    def run(
        self,
        departments: list[dict],
        beds: list[dict],
        patients: list[dict],
        scenarios: list | None = None,
        arrivals: list[PatientArrival] | None = None,
        *,
        scenario_rng: np.random.Generator,
    ) -> dict:
        self.events = []
        self.bed_assignments = []
        self.bed_closures = []

        dept_type = {d["department_id"]: d["department_type"] for d in departments}
        beds_by_dept: dict[str, list[str]] = defaultdict(list)
        for b in beds:
            beds_by_dept[b["department_id"]].append(b["bed_id"])

        closed = self._staffing_reductions(beds_by_dept, scenarios or [], scenario_rng)

        # Routing weights use each department's actual (open) bed count, not the
        # type's configured mean (C-4).
        bed_counts = {
            dept_id: sum(1 for b in bed_ids if b not in closed.get(dept_id, set()))
            for dept_id, bed_ids in beds_by_dept.items()
        }

        if arrivals is None:
            arrivals, _ = self.arrivals(departments, patients)

        patient_arrivals = self._route(arrivals, departments, bed_counts)

        self.env = simpy.Environment()
        self.bed_stores = {}
        for dept_id, bed_ids in beds_by_dept.items():
            closed_ids = closed.get(dept_id, set())
            store = simpy.Store(self.env)
            store.items = [b for b in bed_ids if b not in closed_ids]
            self.bed_stores[dept_id] = store

        for arrival in patient_arrivals:
            self.env.process(self._patient(arrival, dept_type))

        # C-6: drain phase. The simulation runs to completion; a patient admitted
        # near period.end may discharge after period.end (documented policy).
        self.env.run()

        self.events.sort(key=lambda e: e["occurred_at"])
        self.bed_assignments.sort(key=lambda b: b["admitted_at"])
        return {
            "adt_events": self.events,
            "bed_assignments": self.bed_assignments,
            "bed_closures": self.bed_closures,
        }

    def _staffing_reductions(self, beds_by_dept, scenarios, rng) -> dict:
        closed: dict[str, set[str]] = defaultdict(set)
        for sc in scenarios:
            if sc.kind != "staffing_reduction":
                continue
            for dept_id, bed_ids in beds_by_dept.items():
                n_close = round(len(bed_ids) * sc.magnitude)
                if n_close <= 0:
                    continue
                for bed_id in rng.choice(bed_ids, size=n_close, replace=False):
                    if bed_id in closed[dept_id]:
                        continue
                    closed[dept_id].add(bed_id)
                    self.bed_closures.append(
                        {
                            "bed_id": bed_id,
                            "department_id": dept_id,
                            "closure_reason": sc.name,
                            "start": self.period.start,
                            "end": self.period.end,
                        }
                    )
        return closed

    def arrivals(
        self,
        departments: list[dict],
        patients: list[dict],
        start_day: int = 0,
        end_day: int | None = None,
        patient_index: int = 0,
    ) -> tuple[list[PatientArrival], int]:
        patient_ids = [p["patient_id"] for p in patients]
        profile = SeasonalityProfile(self.config.seasonality) if self.config.seasonality else None

        if end_day is None:
            end_day = self.period.days

        arrivals: list[PatientArrival] = []
        for day_offset in range(start_day, end_day):
            day = self.period.start + timedelta(days=day_offset)
            factor = profile.factor(day) if profile else 1.0

            n_ed = int(self.rng.poisson(self.config.ed_arrival_rate_per_day * factor))
            for _ in range(n_ed):
                if patient_index >= len(patient_ids):
                    self._warn_demand_capped()
                    break
                arrivals.append(self._arrival(patient_ids[patient_index], day, "emergency"))
                patient_index += 1

            if day.weekday() < 5:
                n_elec = int(self.rng.poisson(self.config.elective_arrival_rate_per_day * factor))
                for _ in range(n_elec):
                    if patient_index >= len(patient_ids):
                        self._warn_demand_capped()
                        break
                    arrivals.append(self._arrival(patient_ids[patient_index], day, "elective"))
                    patient_index += 1

        arrivals.sort(key=lambda a: a.arrival_offset_hours)
        return arrivals, patient_index

    def _warn_demand_capped(self) -> None:
        if not self._demand_capped_warned:
            self._demand_capped_warned = True
            warnings.warn(
                "arrival demand exceeded the patient pool; remaining arrivals were "
                "truncated. Increase num_patients or lower arrival rates.",
                RuntimeWarning,
                stacklevel=3,
            )

    def _arrival(self, patient_id: str, day, arrival_type: str) -> PatientArrival:
        if arrival_type == "emergency":
            hour_of_day = float(self.rng.uniform(*self.config.ed_arrival_hour_window))
        else:
            hour_of_day = float(self.rng.uniform(*self.config.elective_arrival_hour_window))

        arrival_offset_hours = self._arrival_offset(day, hour_of_day)
        acuity = self._acuity()
        transfer_roll = float(self.rng.random())
        transfer = arrival_type == "emergency" and (
            acuity == "high" or transfer_roll < self.config.ed_transfer_probability
        )
        discharge_delay_hours = float(self.rng.exponential(self.config.discharge_delay_mean_hours))
        event_lags = tuple(
            int(x)
            for x in self.rng.integers(
                self.config.recorded_at_lag_minutes[0],
                self.config.recorded_at_lag_minutes[1],
                size=_MAX_EVENT_LAGS,
            )
        )
        shape = self.config.los_gamma_shape
        los_unit = float(self.rng.gamma(shape=shape, scale=1.0 / shape))
        los_unit_2 = float(self.rng.gamma(shape=shape, scale=1.0 / shape))
        route_roll = float(self.rng.random())
        route_roll_2 = float(self.rng.random())

        return PatientArrival(
            patient_id=patient_id,
            arrival_offset_hours=arrival_offset_hours,
            arrival_type=arrival_type,
            acuity=acuity,
            discharge_delay_hours=discharge_delay_hours,
            event_lag_minutes=event_lags,
            route_roll=route_roll,
            route_roll_2=route_roll_2,
            los_unit=los_unit,
            los_unit_2=los_unit_2,
            transfer=transfer,
        )

    def _route(
        self,
        arrivals: list[PatientArrival],
        departments: list[dict],
        bed_counts: dict[str, int],
    ) -> list[PatientArrival]:
        dept_type = {d["department_id"]: d["department_type"] for d in departments}
        by_class: dict[str, list[str]] = {"ed": [], "icu": [], "inpatient": []}
        for d in departments:
            by_class[self._classify(d["department_type"])].append(d["department_id"])

        routed: list[PatientArrival] = []
        for a in sorted(arrivals, key=lambda x: x.arrival_offset_hours):
            transfer = False
            transfer_dept_id = ""
            ed_los_hours = 0.0
            los_hours = 0.0
            diverted = False

            if a.arrival_type == "emergency":
                dept_id = self._choose_dept_by_roll(by_class["ed"], bed_counts, a.route_roll)
                if dept_id is None:
                    diverted = True
                    dept_id = self._divert_dept(by_class, "ed", departments)
                else:
                    ed_los_hours = a.los_unit_2 * self._los_scale(dept_type[dept_id], a.acuity)
                    if a.transfer:
                        target = self._route_target(by_class, bed_counts, a.acuity, a.route_roll_2)
                        if target is not None:
                            transfer = True
                            transfer_dept_id = target
                            los_hours = a.los_unit * self._los_scale(dept_type[target], a.acuity)
            else:
                dept_id = self._route_target(by_class, bed_counts, a.acuity, a.route_roll)
                if dept_id is None:
                    diverted = True
                    dept_id = self._divert_dept(
                        by_class, "icu" if a.acuity == "high" else "inpatient", departments
                    )
                else:
                    los_hours = a.los_unit * self._los_scale(dept_type[dept_id], a.acuity)

            routed.append(
                replace(
                    a,
                    dept_id=dept_id,
                    transfer=transfer,
                    transfer_dept_id=transfer_dept_id,
                    ed_los_hours=ed_los_hours,
                    los_hours=los_hours,
                    diverted=diverted,
                )
            )
        return routed

    def _divert_dept(self, by_class, class_name: str, departments: list[dict]) -> str:
        """A valid department id for a diverted patient's events (no open bed)."""
        if by_class[class_name]:
            return by_class[class_name][0]
        if by_class["inpatient"]:
            return by_class["inpatient"][0]
        return departments[0]["department_id"] if departments else ""

    def _classify(self, dept_type: str) -> str:
        bed_types = self.config.departments[dept_type].bed_types
        if "ED" in bed_types:
            return "ed"
        if "ICU" in bed_types:
            return "icu"
        return "inpatient"

    def _choose_dept_by_roll(
        self, dept_ids: list[str], bed_counts: dict[str, int], roll: float
    ) -> str | None:
        candidates = [d for d in dept_ids if bed_counts.get(d, 0) > 0]
        if not candidates:
            return None
        weights = np.array([bed_counts[d] for d in candidates], dtype=float)
        cum = np.cumsum(weights / weights.sum())
        idx = int(np.searchsorted(cum, roll, side="left"))
        return candidates[min(idx, len(candidates) - 1)]

    def _first_open(self, dept_ids: list[str], bed_counts: dict[str, int]) -> str | None:
        for d in dept_ids:
            if bed_counts.get(d, 0) > 0:
                return d
        return None

    def _route_target(
        self, by_class: dict[str, list[str]], bed_counts: dict[str, int], acuity: str, roll: float
    ) -> str | None:
        if acuity == "high":
            dept_id = self._choose_dept_by_roll(by_class["icu"], bed_counts, roll)
            if dept_id is not None:
                return dept_id
            return self._first_open(by_class["inpatient"], bed_counts)
        return self._choose_dept_by_roll(by_class["inpatient"], bed_counts, roll)

    def _patient(self, arrival: PatientArrival, dept_type: dict[str, str]):
        # C-1: wait for the patient's actual arrival time before doing anything.
        yield self.env.timeout(arrival.arrival_offset_hours)

        lags = iter(arrival.event_lag_minutes)
        arrived_at = self._dt(self.env.now)
        self._event(
            "arrival",
            arrival.patient_id,
            arrival.dept_id,
            None,
            arrived_at,
            arrival.arrival_type,
            next(lags),
        )

        if arrival.diverted:
            # No open bed in the target class (e.g. a 1.0 staffing reduction).
            self._event(
                "left_without_being_seen",
                arrival.patient_id,
                arrival.dept_id,
                None,
                arrived_at,
                arrival.arrival_type,
                next(lags),
            )
            return

        store = self.bed_stores[arrival.dept_id]
        bed_id = yield store.get()
        admitted_at = self._dt(self.env.now)
        self._event(
            "admitted",
            arrival.patient_id,
            arrival.dept_id,
            bed_id,
            admitted_at,
            arrival.arrival_type,
            next(lags),
        )

        if arrival.arrival_type == "emergency":
            yield self.env.timeout(arrival.ed_los_hours)
            ready_at = self._dt(self.env.now)
            self._event(
                "medically_ready",
                arrival.patient_id,
                arrival.dept_id,
                bed_id,
                ready_at,
                arrival.arrival_type,
                next(lags),
            )

            if arrival.transfer:
                self._event(
                    "transferred",
                    arrival.patient_id,
                    arrival.dept_id,
                    bed_id,
                    ready_at,
                    arrival.arrival_type,
                    next(lags),
                )
                yield self.env.timeout(self.config.turnover_hours)
                yield store.put(bed_id)

                store2 = self.bed_stores[arrival.transfer_dept_id]
                bed2 = yield store2.get()
                admitted2_at = self._dt(self.env.now)
                self._event(
                    "admitted",
                    arrival.patient_id,
                    arrival.transfer_dept_id,
                    bed2,
                    admitted2_at,
                    arrival.arrival_type,
                    next(lags),
                )
                yield self.env.timeout(arrival.los_hours)
                ready2_at = self._dt(self.env.now)
                self._event(
                    "medically_ready",
                    arrival.patient_id,
                    arrival.transfer_dept_id,
                    bed2,
                    ready2_at,
                    arrival.arrival_type,
                    next(lags),
                )
                yield self.env.timeout(arrival.discharge_delay_hours)
                discharged_at = self._dt(self.env.now)
                self._event(
                    "discharged",
                    arrival.patient_id,
                    arrival.transfer_dept_id,
                    bed2,
                    discharged_at,
                    arrival.arrival_type,
                    next(lags),
                )
                self.bed_assignments.append(
                    self._assignment(
                        arrival.patient_id, arrival.dept_id, bed_id, admitted_at, ready_at
                    )
                )
                self.bed_assignments.append(
                    self._assignment(
                        arrival.patient_id,
                        arrival.transfer_dept_id,
                        bed2,
                        admitted2_at,
                        discharged_at,
                    )
                )
                yield self.env.timeout(self.config.turnover_hours)
                yield store2.put(bed2)
            else:
                yield self.env.timeout(arrival.discharge_delay_hours)
                discharged_at = self._dt(self.env.now)
                self._event(
                    "discharged",
                    arrival.patient_id,
                    arrival.dept_id,
                    bed_id,
                    discharged_at,
                    arrival.arrival_type,
                    next(lags),
                )
                self.bed_assignments.append(
                    self._assignment(
                        arrival.patient_id, arrival.dept_id, bed_id, admitted_at, discharged_at
                    )
                )
                yield self.env.timeout(self.config.turnover_hours)
                yield store.put(bed_id)
        else:
            yield self.env.timeout(arrival.los_hours)
            ready_at = self._dt(self.env.now)
            self._event(
                "medically_ready",
                arrival.patient_id,
                arrival.dept_id,
                bed_id,
                ready_at,
                arrival.arrival_type,
                next(lags),
            )
            yield self.env.timeout(arrival.discharge_delay_hours)
            discharged_at = self._dt(self.env.now)
            self._event(
                "discharged",
                arrival.patient_id,
                arrival.dept_id,
                bed_id,
                discharged_at,
                arrival.arrival_type,
                next(lags),
            )
            self.bed_assignments.append(
                self._assignment(
                    arrival.patient_id, arrival.dept_id, bed_id, admitted_at, discharged_at
                )
            )
            yield self.env.timeout(self.config.turnover_hours)
            yield store.put(bed_id)

    def _assignment(self, patient_id, dept_id, bed_id, admitted_at, discharged_at) -> dict:
        return {
            "assignment_id": f"BA_{len(self.bed_assignments):06d}",
            "patient_id": patient_id,
            "bed_id": bed_id,
            "department_id": dept_id,
            "admitted_at": admitted_at,
            "discharged_at": discharged_at,
        }

    def _event(
        self, event_type, patient_id, dept_id, bed_id, occurred_at, arrival_type, lag_minutes
    ):
        # Add the recording lag in the elapsed/UTC domain, not wall-clock time,
        # so recorded_at never lands in a daylight-saving gap.
        lag = timedelta(minutes=int(lag_minutes))
        recorded_at = (occurred_at.astimezone(UTC) + lag).astimezone(self.period.tz)
        self.events.append(
            {
                "event_id": f"ADT_{len(self.events):06d}",
                "event_type": event_type,
                "patient_id": patient_id,
                "department_id": dept_id,
                "bed_id": bed_id,
                "arrival_type": arrival_type,
                "occurred_at": occurred_at,
                "recorded_at": recorded_at,
            }
        )

    def _acuity(self) -> str:
        labels = list(self.config.acuity_probabilities)
        probs = [float(self.config.acuity_probabilities[k]) for k in labels]
        return str(self.rng.choice(labels, p=probs))

    def _los_scale(self, dept_type: str, acuity: str) -> float:
        """Mean length of stay in hours, given a department type and acuity.

        Multiplied by a pre-drawn unit gamma in ``_route`` so the random part of
        the draw is independent of the (scenario-dependent) routing.
        """
        mean_days = self.config.los_days[dept_type]
        factor = self.config.acuity_los_multipliers[acuity]
        return mean_days * 24.0 * factor

    def _arrival_offset(self, day, hour_of_day: float) -> float:
        """Elapsed hours from period start for a local hour-of-day on ``day``.

        Constructs the wall-clock time in the period's local zone and measures the
        true elapsed time back to the period start, so daylight-saving shifts are
        accounted for rather than hard-coding 24-hour days.
        """
        total_minutes = min(round(hour_of_day * 60), 23 * 60 + 59)
        hour, minute = divmod(total_minutes, 60)
        local_dt = datetime.combine(day, time(hour, minute), tzinfo=self.period.tz)
        return (local_dt - self._start_utc).total_seconds() / 3600.0

    def _dt(self, hour: float) -> datetime:
        return (self._start_utc + timedelta(hours=hour)).astimezone(self.period.tz)
