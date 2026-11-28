from __future__ import annotations

import numpy as np

from common.config.models import SimulationPeriod
from common.generators.base import Generator
from common.generators.person import PersonGenerator

from ..config.models import HospitalSystemConfig


class PatientGenerator(Generator):
    """Generates the hospital patient population (identity + demographics)."""

    def __init__(
        self,
        rng: np.random.Generator,
        config: HospitalSystemConfig,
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
                    "patient_id": f"PAT_{i:05d}",
                    "first_name": person["first_name"],
                    "last_name": person["last_name"],
                    "sex": person["sex"],
                    "race": person["race"],
                    "age": person["age"],
                }
            )
        return records
