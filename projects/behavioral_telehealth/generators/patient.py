from __future__ import annotations

from datetime import timedelta

import numpy as np

from common.config.models import SimulationPeriod
from common.generators.base import Generator
from common.generators.person import PersonGenerator
from common.simulation.seasonality import SeasonalityProfile

from ..config.models import BehavioralTelehealthConfig


class PatientGenerator(Generator):
    """Generates patients, their insurance coverage, and intake episodes."""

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
        self._person = PersonGenerator(rng, config.demographics, seed=seed)

    def patients(self) -> list[dict]:
        records = []
        for i in range(self.config.num_patients):
            person = self._person.person()
            records.append(
                {
                    "patient_id": f"PAT_{i:06d}",
                    "first_name": person["first_name"],
                    "last_name": person["last_name"],
                    "sex": person["sex"],
                    "race": person["race"],
                    "age": person["age"],
                    "state": str(self.rng.choice(self.config.states)),
                    "phone": person["phone"],
                    "email": person["email"],
                }
            )
        return records

    def coverage(self, plans: list[dict]) -> list[dict]:
        plan_ids = [p["plan_id"] for p in plans]
        records = []
        for i in range(self.config.num_patients):
            patient_id = f"PAT_{i:06d}"
            if self.rng.random() < 0.9:
                records.append(
                    {
                        "patient_id": patient_id,
                        "plan_id": str(self.rng.choice(plan_ids)),
                        "effective_date": self.period.start - timedelta(days=90),
                        "termination_date": None,
                    }
                )
        return records

    def intakes(self) -> list[dict]:
        profile = SeasonalityProfile(self.config.seasonality) if self.config.seasonality else None
        records = []
        for i in range(self.config.num_patients):
            patient_id = f"PAT_{i:06d}"
            referral_date = self._referral_date(profile)
            completed = self.rng.random() > 0.25
            records.append(
                {
                    "intake_id": f"INT_{i:06d}",
                    "patient_id": patient_id,
                    "referral_date": referral_date,
                    "referral_source": str(self.rng.choice(self.config.referral_sources)),
                    "presenting_concern": str(self.rng.choice(self.config.presenting_concerns)),
                    "service_needed": str(self.rng.choice(self.config.services)),
                    "intake_status": "completed" if completed else "abandoned",
                    "completion_date": referral_date + timedelta(days=int(self.rng.integers(0, 14)))
                    if completed
                    else None,
                }
            )
        return records

    def _referral_date(self, profile: SeasonalityProfile | None):
        while True:
            d = self.period.start + timedelta(days=int(self.rng.integers(0, self.period.days)))
            if profile is None or self.rng.random() <= profile.factor(d) / profile.max_factor:
                return d
