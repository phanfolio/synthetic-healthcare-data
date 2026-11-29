from __future__ import annotations

from datetime import date

from common.config.models import SeasonalityConfig


class SeasonalityProfile:
    """Computes a date-specific demand multiplier from a seasonal config."""

    def __init__(self, config: SeasonalityConfig) -> None:
        self.monthly = config.monthly_factors
        self.weekend_factor = config.weekend_factor
        self.max_factor = max(self.monthly) * max(1.0, self.weekend_factor)
        if self.max_factor <= 0:
            raise ValueError("seasonality profile must have a positive max_factor")

    def factor(self, d: date) -> float:
        base = self.monthly[d.month - 1]
        if d.weekday() >= 5:
            base *= self.weekend_factor
        return base
