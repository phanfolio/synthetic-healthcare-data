from __future__ import annotations

import numpy as np

from common.generators.base import Generator

from ..config.models import HospitalSystemConfig


class ClinicalGenerator(Generator):
    """Derives hospital encounters (with diagnoses) from bed assignments."""

    def __init__(self, rng: np.random.Generator, config: HospitalSystemConfig) -> None:
        super().__init__(rng)
        self.config = config

    def encounters(self, bed_assignments: list[dict]) -> list[dict]:
        records = []
        for ba in bed_assignments:
            records.append(
                {
                    "encounter_id": ba["assignment_id"],
                    "patient_id": ba["patient_id"],
                    "department_id": ba["department_id"],
                    "admitted_at": ba["admitted_at"],
                    "discharged_at": ba["discharged_at"],
                    "diagnosis": str(self.rng.choice(self.config.diagnoses)),
                }
            )
        return records
