from __future__ import annotations

from common.generators.base import Generator

from ..config.models import BehavioralTelehealthConfig


class InsuranceGenerator(Generator):
    """Generates payers and plans for the behavioral-telehealth project."""

    def __init__(self, rng, config: BehavioralTelehealthConfig) -> None:
        super().__init__(rng)
        self.config = config

    def payers(self) -> list[dict]:
        return [
            {"payer_id": f"PAYER_{i:03d}", "name": payer.name}
            for i, payer in enumerate(self.config.payers)
        ]

    def plans(self) -> list[dict]:
        records = []
        plan_index = 0
        for payer_index, payer in enumerate(self.config.payers):
            payer_id = f"PAYER_{payer_index:03d}"
            for plan_name in payer.plans:
                records.append(
                    {
                        "plan_id": f"PLAN_{plan_index:03d}",
                        "payer_id": payer_id,
                        "name": plan_name,
                    }
                )
                plan_index += 1
        return records
