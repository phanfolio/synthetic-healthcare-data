from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timedelta

import numpy as np
import simpy

from common.config.models import SimulationPeriod
from common.generators.base import Generator
from common.simulation.seasonality import SeasonalityProfile

from ..config.models import HospitalSystemConfig


class AdtSimulation(Generator):
    """Discrete-event simulation of patient flow through hospital beds.

    Patients arrive (emergency + elective), request a bed in a target
    department, queue when it is full, occupy a specific bed, stay for a
    length-of-stay drawn from a department/acuity-dependent distribution, are
    discharged, and release the bed after a turnover delay.

    Uses SimPy; randomness is supplied by a seeded NumPy stream so the run is
    reproducible given the same seed.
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

    def run(
        self,
        departments: list[dict],
        beds: list[dict],
        patients: list[dict],
        scenarios: list | None = None,
        arrivals: list | None = None,
        scenario_rng=None,
    ) -> dict:
        dept_type = {d["department_id"]: d["department_type"] for d in departments}
        beds_by_dept: dict[str, list[str]] = defaultdict(list)
        for b in beds:
            beds_by_dept[b["department_id"]].append(b["bed_id"])

        self.events: list[dict] = []
        self.bed_assignments: list[dict] = []
        self.bed_closures: list[dict] = []

        closed = self._staffing_reductions(beds_by_dept, scenarios or [], scenario_rng or self.rng)

        self.env = simpy.Environment()
        self.bed_stores = {}
        for dept_id, bed_ids in beds_by_dept.items():
            closed_ids = closed.get(dept_id, set())
            store = simpy.Store(self.env)
            store.items = [b for b in bed_ids if b not in closed_ids]
            self.bed_stores[dept_id] = store

        if arrivals is None:
            arrivals, _ = self.arrivals(departments, patients)

        for arrival in arrivals:
            self.env.process(self._patient(arrival, dept_type))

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
    ) -> tuple[list[tuple], int]:
        dept_type = {d["department_id"]: d["department_type"] for d in departments}
        dept_ids = [d["department_id"] for d in departments]
        weights = np.array(
            [self.config.departments[dept_type[i]].mean_beds for i in dept_ids], dtype=float
        )
        weights = weights / weights.sum()
        patient_ids = [p["patient_id"] for p in patients]
        profile = SeasonalityProfile(self.config.seasonality) if self.config.seasonality else None

        if end_day is None:
            end_day = self.period.days

        arrivals: list[tuple] = []
        for day_offset in range(start_day, end_day):
            day = self.period.start + timedelta(days=day_offset)
            factor = profile.factor(day) if profile else 1.0

            n_ed = int(self.rng.poisson(self.config.ed_arrival_rate_per_day * factor))
            for _ in range(n_ed):
                if patient_index >= len(patient_ids):
                    break
                hour = day_offset * 24 + float(self.rng.uniform(0, 24))
                dept_id = dept_ids[int(self.rng.choice(len(dept_ids), p=weights))]
                arrivals.append(
                    (patient_ids[patient_index], hour, "emergency", dept_id, self._acuity())
                )
                patient_index += 1

            if day.weekday() < 5:
                n_elec = int(self.rng.poisson(self.config.elective_arrival_rate_per_day * factor))
                for _ in range(n_elec):
                    if patient_index >= len(patient_ids):
                        break
                    hour = day_offset * 24 + float(self.rng.uniform(8, 16))
                    dept_id = dept_ids[int(self.rng.choice(len(dept_ids), p=weights))]
                    arrivals.append(
                        (patient_ids[patient_index], hour, "elective", dept_id, self._acuity())
                    )
                    patient_index += 1

        arrivals.sort(key=lambda a: a[1])
        return arrivals, patient_index

    def _patient(self, arrival: tuple, dept_type: dict[str, str]):
        patient_id, arrival_hour, arrival_type, dept_id, acuity = arrival
        arrived_at = self._dt(arrival_hour)
        self._event("arrival", patient_id, dept_id, None, arrived_at, arrival_type)

        store = self.bed_stores[dept_id]
        bed_id = yield store.get()
        admitted_at = self._dt(self.env.now)
        self._event("admitted", patient_id, dept_id, bed_id, admitted_at, arrival_type)

        los_hours = self._los_hours(dept_type[dept_id], acuity)
        yield self.env.timeout(los_hours)
        medically_ready_at = self._dt(self.env.now)
        self._event(
            "medically_ready", patient_id, dept_id, bed_id, medically_ready_at, arrival_type
        )

        delay_hours = float(self.rng.exponential(self.config.discharge_delay_mean_hours))
        yield self.env.timeout(delay_hours)

        discharged_at = self._dt(self.env.now)
        self._event("discharged", patient_id, dept_id, bed_id, discharged_at, arrival_type)
        self.bed_assignments.append(
            {
                "assignment_id": f"BA_{len(self.bed_assignments):06d}",
                "patient_id": patient_id,
                "bed_id": bed_id,
                "department_id": dept_id,
                "admitted_at": admitted_at,
                "discharged_at": discharged_at,
            }
        )

        yield self.env.timeout(self.config.turnover_hours)
        yield store.put(bed_id)

    def _event(self, event_type, patient_id, dept_id, bed_id, occurred_at, arrival_type=None):
        lag = timedelta(minutes=int(self.rng.integers(1, 30)))
        self.events.append(
            {
                "event_id": f"ADT_{len(self.events):06d}",
                "event_type": event_type,
                "patient_id": patient_id,
                "department_id": dept_id,
                "bed_id": bed_id,
                "arrival_type": arrival_type,
                "occurred_at": occurred_at,
                "recorded_at": occurred_at + lag,
            }
        )

    def _acuity(self) -> str:
        return str(self.rng.choice(["low", "moderate", "high"], p=[0.5, 0.35, 0.15]))

    def _los_hours(self, dept_type: str, acuity: str) -> float:
        mean_days = self.config.los_days.get(dept_type, 4.0)
        factor = {"low": 0.7, "moderate": 1.0, "high": 1.6}[acuity]
        mean_hours = mean_days * 24 * factor
        return float(self.rng.gamma(shape=1.5, scale=mean_hours / 1.5))

    def _dt(self, hour: float) -> datetime:
        start = datetime.combine(self.period.start, time.min, tzinfo=self.period.tz)
        return start + timedelta(hours=hour)
