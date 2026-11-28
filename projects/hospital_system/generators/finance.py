from __future__ import annotations

import numpy as np

from common.generators.base import Generator

from ..config.models import HospitalSystemConfig


class FinanceGenerator(Generator):
    """Derives staffing costs from planned shifts and hypothetical wage rates."""

    def __init__(self, rng: np.random.Generator, config: HospitalSystemConfig) -> None:
        super().__init__(rng)
        self.config = config

    def staffing_costs(self, shifts: list[dict], employees: list[dict]) -> list[dict]:
        role_of = {e["employee_id"]: e["role"] for e in employees}
        records = []
        for s in shifts:
            rate = self.config.wage_rates.get(role_of[s["employee_id"]], 0.0)
            hours = self._shift_hours(s["start_hour"], s["end_hour"])
            records.append(
                {
                    "shift_id": s["shift_id"],
                    "employee_id": s["employee_id"],
                    "department_id": s["department_id"],
                    "hours": hours,
                    "wage_rate": rate,
                    "cost": round(hours * rate, 2),
                }
            )
        return records

    @staticmethod
    def _shift_hours(start_hour: int, end_hour: int) -> float:
        if end_hour < start_hour:
            return float(end_hour + 24 - start_hour)
        return float(end_hour - start_hour)
