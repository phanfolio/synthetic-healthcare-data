from __future__ import annotations

import numpy as np

from common.generators.base import Generator

from ..config.models import BehavioralTelehealthConfig


class ClinicalGenerator(Generator):
    """Generates encounters and assessment observations from completed appointments.

    Clinical content is intentionally simplified and not clinically validated;
    assessment scores are synthetic observations shaped only for relational
    consistency with the presenting concern.
    """

    def __init__(self, rng: np.random.Generator, config: BehavioralTelehealthConfig) -> None:
        super().__init__(rng)
        self.config = config

    def encounters(
        self, appointments: list[dict], requests: list[dict], intakes: list[dict]
    ) -> list[dict]:
        request_by_id = {r["request_id"]: r for r in requests}
        intake_by_id = {i["intake_id"]: i for i in intakes}
        records = []
        for appt in appointments:
            if appt["status"] != "completed":
                continue
            req = request_by_id[appt["request_id"]]
            intake = intake_by_id[req["intake_id"]]
            records.append(
                {
                    "encounter_id": f"ENC_{len(records):06d}",
                    "appointment_id": appt["appointment_id"],
                    "patient_id": appt["patient_id"],
                    "provider_id": appt["provider_id"],
                    "encounter_date": appt["scheduled_start"],
                    "service": req["service"],
                    "presenting_concern": intake["presenting_concern"],
                }
            )
        return records

    def assessments(self, encounters: list[dict]) -> list[dict]:
        records = []
        for enc in encounters:
            for assessment_type, elevated, max_score in (
                ("PHQ-9", enc["presenting_concern"] == "Depression", 27),
                ("GAD-7", enc["presenting_concern"] == "Anxiety", 21),
            ):
                records.append(
                    {
                        "assessment_id": f"ASS_{len(records):06d}",
                        "encounter_id": enc["encounter_id"],
                        "patient_id": enc["patient_id"],
                        "assessment_type": assessment_type,
                        "score": self._score(elevated, max_score),
                        "assessed_at": enc["encounter_date"],
                    }
                )
        return records

    def _score(self, elevated: bool, max_score: int) -> int:
        mean = max_score * (0.6 if elevated else 0.3)
        std = max_score * 0.15
        value = int(self.rng.normal(mean, std))
        return max(0, min(max_score, value))
