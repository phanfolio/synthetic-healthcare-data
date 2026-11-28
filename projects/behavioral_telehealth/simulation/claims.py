from __future__ import annotations

from datetime import timedelta

import numpy as np

from common.config.models import SimulationPeriod
from common.generators.base import Generator

from ..config.models import BehavioralTelehealthConfig


class ClaimsSimulation(Generator):
    """Simulates the claim lifecycle: submission, adjudication, and payment.

    Claims are modeled as a longitudinal process (submit → adjudicate →
    deny/resubmit → pay) rather than static rows with a random payment status.
    Service charges come from config (hypothetical, not commercial rates).
    """

    def __init__(
        self,
        rng: np.random.Generator,
        config: BehavioralTelehealthConfig,
        period: SimulationPeriod,
    ) -> None:
        super().__init__(rng)
        self.config = config
        self.period = period

    def run(self, encounters: list[dict], coverage: list[dict]) -> dict:
        patient_plan = {c["patient_id"]: c["plan_id"] for c in coverage}

        claims: list[dict] = []
        claim_lines: list[dict] = []
        events: list[dict] = []
        payments: list[dict] = []

        for enc in encounters:
            claim_id = f"CLM_{len(claims):06d}"
            service = enc["service"]
            charge = self.config.service_fees.get(service, 0.0)
            code = self.config.service_codes.get(service, "UNKNOWN")

            submitted_at = enc["encounter_date"] + timedelta(days=int(self.rng.integers(0, 4)))

            claims.append(
                {
                    "claim_id": claim_id,
                    "encounter_id": enc["encounter_id"],
                    "patient_id": enc["patient_id"],
                    "provider_id": enc["provider_id"],
                    "plan_id": patient_plan.get(enc["patient_id"]),
                    "total_charge": charge,
                    "status": "pending",
                    "submitted_date": submitted_at,
                }
            )
            claim_lines.append(
                {
                    "claim_line_id": f"CLL_{len(claim_lines):06d}",
                    "claim_id": claim_id,
                    "service_code": code,
                    "charge": charge,
                }
            )
            events.append(
                {
                    "claim_id": claim_id,
                    "event_type": "submitted",
                    "at": submitted_at,
                    "amount": charge,
                    "denial_reason": None,
                }
            )

            adjudicated_at = submitted_at + timedelta(days=int(self.rng.integers(5, 31)))
            if self.rng.random() < self.config.claim_denial_rate:
                reason = str(self.rng.choice(self.config.denial_reasons))
                events.append(
                    {
                        "claim_id": claim_id,
                        "event_type": "denied",
                        "at": adjudicated_at,
                        "amount": 0.0,
                        "denial_reason": reason,
                    }
                )
                if self.rng.random() < self.config.resubmission_rate:
                    resubmit_at = adjudicated_at + timedelta(days=int(self.rng.integers(5, 30)))
                    events.append(
                        {
                            "claim_id": claim_id,
                            "event_type": "resubmitted",
                            "at": resubmit_at,
                            "amount": charge,
                            "denial_reason": None,
                        }
                    )
                    self._pay(
                        claim_id,
                        charge,
                        resubmit_at + timedelta(days=int(self.rng.integers(5, 31))),
                        events,
                        payments,
                    )
                    claims[-1]["status"] = "paid"
                else:
                    claims[-1]["status"] = "denied"
            else:
                self._pay(
                    claim_id,
                    charge,
                    adjudicated_at + timedelta(days=int(self.rng.integers(0, 45))),
                    events,
                    payments,
                )
                claims[-1]["status"] = "paid"

        return {
            "claims": claims,
            "claim_lines": claim_lines,
            "claim_events": events,
            "payments": payments,
        }

    def _pay(self, claim_id, amount, paid_at, events, payments) -> None:
        events.append(
            {
                "claim_id": claim_id,
                "event_type": "paid",
                "at": paid_at,
                "amount": amount,
                "denial_reason": None,
            }
        )
        payments.append(
            {
                "payment_id": f"PAY_{len(payments):06d}",
                "claim_id": claim_id,
                "amount": amount,
                "paid_at": paid_at,
            }
        )
