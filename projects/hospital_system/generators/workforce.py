from __future__ import annotations

from datetime import timedelta

import numpy as np
from faker import Faker

from common.config.models import SimulationPeriod
from common.generators.base import Generator

from ..config.models import HospitalSystemConfig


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

    def shifts(self, employees: list[dict]) -> list[dict]:
        rng = self._shifts_rng
        records = []
        day = self.period.start
        while day <= self.period.end:
            for emp in employees:
                n_days = int(rng.integers(3, 5))
                weekdays = rng.choice(range(7), size=n_days, replace=False)
                for weekday in weekdays:
                    shift_date = day + timedelta(days=int(weekday))
                    if shift_date > self.period.end:
                        continue
                    shift_type = str(rng.choice(self.config.shift_types))
                    start_hour, end_hour = self.config.shift_hours[shift_type]
                    records.append(
                        {
                            "shift_id": f"SHF_{len(records):06d}",
                            "employee_id": emp["employee_id"],
                            "department_id": emp["department_id"],
                            "shift_date": shift_date,
                            "shift_type": shift_type,
                            "start_hour": start_hour,
                            "end_hour": end_hour,
                        }
                    )
            day += timedelta(days=7)
        return records
