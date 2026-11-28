from __future__ import annotations

from datetime import timedelta

import numpy as np
from faker import Faker

from common.config.models import SimulationPeriod
from common.generators.base import Generator

from ..config.models import BehavioralTelehealthConfig


class ProviderGenerator(Generator):
    """Generates providers, their state licenses, and network participation.

    Licenses and network participation are effective-dated so their validity
    can be evaluated at any point in the simulation period.
    """

    def __init__(
        self,
        rng: np.random.Generator,
        config: BehavioralTelehealthConfig,
        period: SimulationPeriod,
        seed: int,
    ) -> None:
        super().__init__(rng)
        self.config = config
        self.period = period
        self._faker = Faker("en_US")
        self._faker.seed_instance(seed)

    def providers(self) -> list[dict]:
        records = []
        for i in range(self.config.num_providers):
            records.append(
                {
                    "provider_id": f"PROV_{i:04d}",
                    "name": self._faker.name(),
                    "specialty": str(self.rng.choice(self.config.specialties)),
                    "max_weekly_appointments": int(self.rng.integers(15, 41)),
                }
            )
        return records

    def licenses(self) -> list[dict]:
        records = []
        states = self.config.states
        for i in range(self.config.num_providers):
            provider_id = f"PROV_{i:04d}"
            n = int(self.rng.integers(1, len(states) + 1))
            for state in self.rng.choice(states, size=n, replace=False):
                effective = self.period.start - timedelta(days=int(self.rng.integers(0, 730)))
                expiration = effective + timedelta(days=365 * int(self.rng.integers(1, 4)))
                records.append(
                    {
                        "provider_id": provider_id,
                        "state": str(state),
                        "license_number": f"LIC-{state}-{int(self.rng.integers(100000, 999999))}",
                        "effective_date": effective,
                        "expiration_date": expiration,
                    }
                )
        return records

    def network_participation(self, plans: list[dict]) -> list[dict]:
        records = []
        plan_ids = [p["plan_id"] for p in plans]
        for i in range(self.config.num_providers):
            provider_id = f"PROV_{i:04d}"
            for plan_id in plan_ids:
                if self.rng.random() < 0.7:
                    records.append(
                        {
                            "provider_id": provider_id,
                            "plan_id": plan_id,
                            "effective_date": self.period.start - timedelta(days=180),
                            "termination_date": None,
                        }
                    )
        return records
