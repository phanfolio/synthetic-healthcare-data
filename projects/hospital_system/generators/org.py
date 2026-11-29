from __future__ import annotations

import numpy as np

from common.generators.base import Generator

from ..config.models import HospitalSystemConfig


class OrgGenerator(Generator):
    """Generates the facility/department/bed organizational structure."""

    def __init__(self, rng: np.random.Generator, config: HospitalSystemConfig) -> None:
        super().__init__(rng)
        self.config = config

    def facilities(self) -> list[dict]:
        return [
            {"facility_id": f"FAC_{i:03d}", "name": f.name}
            for i, f in enumerate(self.config.facilities)
        ]

    def departments(self) -> list[dict]:
        records = []
        for facility_index, facility in enumerate(self.config.facilities):
            for dept_type in facility.departments:
                records.append(
                    {
                        "department_id": f"DEP_{len(records):03d}",
                        "facility_id": f"FAC_{facility_index:03d}",
                        "department_type": dept_type,
                    }
                )
        return records

    def beds(self, departments: list[dict]) -> list[dict]:
        records = []
        for dept in departments:
            spec = self.config.departments[dept["department_type"]]
            jitter = self.config.bed_count_jitter
            n_beds = int(
                self.rng.integers(
                    int(spec.mean_beds * (1.0 - jitter)),
                    int(spec.mean_beds * (1.0 + jitter)) + 1,
                )
            )
            for _ in range(n_beds):
                records.append(
                    {
                        "bed_id": f"BED_{len(records):04d}",
                        "department_id": dept["department_id"],
                        "bed_type": str(self.rng.choice(spec.bed_types)),
                        "status": "available",
                    }
                )
        return records
