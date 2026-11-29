from __future__ import annotations

import numpy as np
import polars as pl

from common.generators.base import Generator

from ..config.models import HospitalSystemConfig


class FinanceGenerator(Generator):
    """Derives staffing costs from planned shifts and hypothetical wage rates."""

    def __init__(self, rng: np.random.Generator, config: HospitalSystemConfig) -> None:
        super().__init__(rng)
        self.config = config

    def staffing_costs(self, shifts: pl.DataFrame, employees: list[dict]) -> pl.DataFrame:
        emp = pl.DataFrame(employees).select(["employee_id", "role"])
        df = shifts.join(emp, on="employee_id", how="left")
        hours = (
            pl.when(pl.col("end_hour") < pl.col("start_hour"))
            .then(pl.col("end_hour") + 24 - pl.col("start_hour"))
            .otherwise(pl.col("end_hour") - pl.col("start_hour"))
            .cast(pl.Float64)
        )
        rate = pl.col("role").replace_strict(self.config.wage_rates, default=0.0)
        return df.select(
            pl.col("shift_id"),
            pl.col("employee_id"),
            pl.col("department_id"),
            hours.alias("hours"),
            rate.alias("wage_rate"),
            (hours * rate).round(2).alias("cost"),
        )
