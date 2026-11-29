from __future__ import annotations

from datetime import date

import numpy as np
import polars as pl
from faker import Faker

from common.config.models import SimulationPeriod
from common.generators.base import Generator

from ..config.models import HospitalSystemConfig

_SHIFT_SCHEMA = {
    "shift_id": pl.Utf8,
    "employee_id": pl.Utf8,
    "department_id": pl.Utf8,
    "shift_date": pl.Date,
    "shift_type": pl.Utf8,
    "start_hour": pl.Int64,
    "end_hour": pl.Int64,
}


class WorkforceGenerator(Generator):
    """Generates employees and their planned shifts over the simulation period."""

    def __init__(
        self,
        config: HospitalSystemConfig,
        period: SimulationPeriod,
        seed: int,
        profile_rng: np.random.Generator,
        shifts_rng: np.random.Generator,
    ) -> None:
        super().__init__(profile_rng)
        self.config = config
        self.period = period
        self._shifts_rng = shifts_rng
        self._faker = Faker("en_US")
        self._faker.seed_instance(seed)

    def employees(self, departments: list[dict]) -> list[dict]:
        records = []
        for i in range(self.config.num_employees):
            department = self.rng.choice(departments)
            records.append(
                {
                    "employee_id": f"EMP_{i:04d}",
                    "name": self._faker.name(),
                    "role": str(self.rng.choice(self.config.roles)),
                    "department_id": department["department_id"],
                }
            )
        return records

    def shifts(self, employees: list[dict]) -> pl.DataFrame:
        rng = self._shifts_rng
        period = self.period
        n_employees = len(employees)
        if n_employees == 0:
            return pl.DataFrame(schema=_SHIFT_SCHEMA)

        n_weeks = (period.end - period.start).days // 7 + 1
        shift_types = self.config.shift_types
        n_types = len(shift_types)

        n_days = rng.integers(3, 5, size=(n_weeks, n_employees))
        order = np.argsort(rng.random((n_weeks, n_employees, 7)), axis=-1)

        n_ew = n_weeks * n_employees
        n_days_flat = n_days.reshape(n_ew)
        keep = np.arange(4)[None, :] < n_days_flat[:, None]
        weekdays = order[:, :, :4].reshape(n_ew, 4)[keep]
        ew_idx = np.repeat(np.arange(n_ew), n_days_flat)

        day_offset = (ew_idx // n_employees) * 7 + weekdays
        emp_idx = ew_idx % n_employees
        max_offset = (period.end - period.start).days
        within = day_offset <= max_offset
        day_offset = day_offset[within]
        emp_idx = emp_idx[within]

        type_idx = rng.integers(n_types, size=day_offset.size)

        start_ordinal = period.start.toordinal()
        shift_dates = [date.fromordinal(start_ordinal + o) for o in day_offset.tolist()]

        type_labels = np.asarray(shift_types)
        shift_hours = self.config.shift_hours
        start_hours = np.asarray([shift_hours[t][0] for t in shift_types])
        end_hours = np.asarray([shift_hours[t][1] for t in shift_types])

        emp_ids = np.asarray([e["employee_id"] for e in employees])
        dept_ids = np.asarray([e["department_id"] for e in employees])

        return pl.DataFrame(
            {
                "shift_id": [f"SHF_{i:06d}" for i in range(day_offset.size)],
                "employee_id": emp_ids[emp_idx],
                "department_id": dept_ids[emp_idx],
                "shift_date": shift_dates,
                "shift_type": type_labels[type_idx],
                "start_hour": start_hours[type_idx],
                "end_hour": end_hours[type_idx],
            }
        )
