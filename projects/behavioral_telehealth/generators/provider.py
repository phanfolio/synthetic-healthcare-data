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
        config: BehavioralTelehealthConfig,
        period: SimulationPeriod,
        seed: int,
        profile_rng: np.random.Generator,
        license_rng: np.random.Generator,
        network_rng: np.random.Generator,
    ) -> None:
        super().__init__(profile_rng)
        self.config = config
        self.period = period
        self._license_rng = license_rng
        self._network_rng = network_rng
        self._faker = Faker("en_US")
        self._faker.seed_instance(seed)

    def providers(self) -> list[dict]:
        records = []
        for i in range(self.config.num_providers):
            provider_id = f"PROV_{i:04d}"
            records.append(
                {
                    "provider_id": provider_id,
                    "name": self._faker.name(),
                    "specialty": str(self.rng.choice(self.config.specialties)),
                    "max_weekly_appointments": self.config.provider_weekly_cap(provider_id),
                }
            )
        return records

    def licenses(self) -> list[dict]:
        records = []
        rng = self._license_rng
        states = self.config.states
        lo = min(self.config.min_licenses_per_provider, len(states))
        for i in range(self.config.num_providers):
            provider_id = f"PROV_{i:04d}"
            n = int(rng.integers(lo, len(states) + 1))
            for state in rng.choice(states, size=n, replace=False):
                effective = self.period.start - timedelta(
                    days=int(rng.integers(0, self.config.license_start_offset_max_days + 1))
                )
                term = int(
                    rng.integers(
                        self.config.min_license_term_days,
                        self.config.max_license_term_days + 1,
                    )
                )
                expiration = effective + timedelta(days=term)
                records.append(
                    {
                        "provider_id": provider_id,
                        "state": str(state),
                        "license_number": f"LIC-{state}-{int(rng.integers(100000, 999999))}",
                        "effective_date": effective,
                        "expiration_date": expiration,
                    }
                )
        return records

    def network_participation(self, plans: list[dict]) -> list[dict]:
        records = []
        rng = self._network_rng
        plan_ids = [p["plan_id"] for p in plans]
        for i in range(self.config.num_providers):
            provider_id = f"PROV_{i:04d}"
            for plan_id in plan_ids:
                if rng.random() < self.config.network_participation_rate:
                    effective = self.period.start - timedelta(
                        days=self.config.network_effective_offset_days
                    )
                    if rng.random() < self.config.network_late_start_rate:
                        effective = self.period.start + timedelta(
                            days=int(rng.integers(0, self.period.days))
                        )
                    termination = None
                    if rng.random() < self.config.network_termination_rate:
                        termination = effective + timedelta(
                            days=int(rng.integers(1, self.period.days + 1))
                        )
                    records.append(
                        {
                            "provider_id": provider_id,
                            "plan_id": plan_id,
                            "effective_date": effective,
                            "termination_date": termination,
                        }
                    )
        return records
