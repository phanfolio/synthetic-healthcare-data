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
        config: BehavioralTelehealthConfig,
        period: SimulationPeriod,
        seed: int,
        profile_rng: np.random.Generator,
        coverage_rng: np.random.Generator,
        intake_rng: np.random.Generator,
    ) -> None:
        super().__init__(profile_rng)
        self.config = config
        self.period = period
        self._coverage_rng = coverage_rng
        self._intake_rng = intake_rng
        self._person = PersonGenerator(profile_rng, config.demographics, seed=seed)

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
        rng = self._coverage_rng
        plan_ids = [p["plan_id"] for p in plans]
        records = []
        for i in range(self.config.num_patients):
            patient_id = f"PAT_{i:06d}"
            if rng.random() < self.config.coverage_rate:
                effective = self.period.start - timedelta(
                    days=self.config.coverage_start_offset_days
                )
                if rng.random() < self.config.coverage_late_start_rate:
                    effective = self.period.start + timedelta(
                        days=int(rng.integers(0, self.period.days))
                    )
                termination = None
                if rng.random() < self.config.coverage_termination_rate:
                    termination = effective + timedelta(
                        days=int(rng.integers(1, self.period.days + 1))
                    )
                records.append(
                    {
                        "patient_id": patient_id,
                        "plan_id": str(rng.choice(plan_ids)),
                        "effective_date": effective,
                        "termination_date": termination,
                    }
                )
        return records

    def intakes(self) -> list[dict]:
        profile = SeasonalityProfile(self.config.seasonality) if self.config.seasonality else None
        rng = self._intake_rng
        records = []
        for i in range(self.config.num_patients):
            patient_id = f"PAT_{i:06d}"
            referral_date = self._referral_date(profile, rng)
            completed = rng.random() > self.config.intake_abandonment_rate
            completion_date = None
            if completed:
                completion_date = referral_date + timedelta(
                    days=int(rng.integers(0, self.config.intake_completion_lag_max_days + 1))
                )
                completion_date = min(completion_date, self.period.end)
            records.append(
                {
                    "intake_id": f"INT_{i:06d}",
                    "patient_id": patient_id,
                    "referral_date": referral_date,
                    "referral_source": str(rng.choice(self.config.referral_sources)),
                    "presenting_concern": str(rng.choice(self.config.presenting_concerns)),
                    "service_needed": str(rng.choice(self.config.services)),
                    "intake_status": "completed" if completed else "abandoned",
                    "completion_date": completion_date,
                }
            )
        return records

    def _referral_date(self, profile: SeasonalityProfile | None, rng) -> object:
        while True:
            d = self.period.start + timedelta(days=int(rng.integers(0, self.period.days)))
            if profile is None or rng.random() <= profile.factor(d) / profile.max_factor:
                return d
