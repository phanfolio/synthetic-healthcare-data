from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timedelta

import numpy as np

from common.config.models import SimulationPeriod
from common.generators.base import Generator

from ..config.models import BehavioralTelehealthConfig
from .scheduling import active_at

# Maps the final claim event type to the claim status projected "as of" the
# simulation horizon (period.end). Open claims are left in a terminal-ish state
# ("submitted"/"pending") rather than emitting post-period events.
_EVENT_STATUS = {
    "submitted": "submitted",
    "denied": "denied",
    "resubmitted": "pending",
    "adjusted": "pending",
    "paid": "paid",
}


class ClaimsSimulation(Generator):
    """Simulates the claim lifecycle: submission, adjudication, and payment.

    Claims are modeled as a longitudinal process (submit → adjudicate →
    deny/resubmit → adjust → pay) rather than static rows with a random payment
    status. Service charges come from config (hypothetical, not commercial
    rates). An allowed amount, patient responsibility, and contractual
    adjustment make ``paid < total_charge`` realistic. Events are clipped at
    the simulation horizon; ``claim.status`` is a projection of the event log
    as of that horizon.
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
        self._period_end_at = datetime.combine(self.period.end, time.max, tzinfo=self.period.tz)

    def run(self, encounters: list[dict], coverage: list[dict]) -> dict:
        coverage_by_patient: dict[str, list[dict]] = defaultdict(list)
        for c in coverage:
            coverage_by_patient[c["patient_id"]].append(c)

        claims: list[dict] = []
        claim_lines: list[dict] = []
        events: list[dict] = []
        payments: list[dict] = []

        for enc in encounters:
            claim_id = f"CLM_{len(claims):06d}"
            service = enc["service"]
            charge = self.config.service_fees[service]
            code = self.config.service_codes[service]

            plan_id = self._active_plan(
                coverage_by_patient.get(enc["patient_id"], []),
                enc["encounter_date"].date(),
            )

            submitted_at = self._clip(
                enc["encounter_date"]
                + timedelta(days=self._lag(self.config.claim_submission_lag_days))
            )

            allowed = round(charge * self.config.allowed_amount_fraction, 2)
            patient_responsibility = round(allowed * self.config.patient_responsibility_fraction, 2)
            paid_amount = round(allowed - patient_responsibility, 2)
            write_off = round(charge - allowed, 2)

            denial_rate = self._denial_rate(plan_id, service)

            claim_events = [
                {
                    "claim_id": claim_id,
                    "event_type": "submitted",
                    "at": submitted_at,
                    "amount": charge,
                    "denial_reason": None,
                }
            ]

            adjudicated_at = submitted_at + timedelta(
                days=self._lag(self.config.claim_adjudication_lag_days)
            )
            if self.rng.random() < denial_rate:
                reason = str(self.rng.choice(self.config.denial_reasons))
                claim_events.append(
                    {
                        "claim_id": claim_id,
                        "event_type": "denied",
                        "at": adjudicated_at,
                        "amount": 0.0,
                        "denial_reason": reason,
                    }
                )
                if self.rng.random() < self.config.resubmission_rate:
                    resubmit_at = adjudicated_at + timedelta(
                        days=self._lag(self.config.claim_resubmission_lag_days)
                    )
                    claim_events.append(
                        {
                            "claim_id": claim_id,
                            "event_type": "resubmitted",
                            "at": resubmit_at,
                            "amount": charge,
                            "denial_reason": None,
                        }
                    )
                    paid_at = resubmit_at + timedelta(
                        days=self._lag(self.config.claim_resubmission_payment_lag_days)
                    )
                    claim_events.append(
                        {
                            "claim_id": claim_id,
                            "event_type": "adjusted",
                            "at": resubmit_at,
                            "amount": write_off,
                            "denial_reason": None,
                        }
                    )
                    claim_events.append(
                        {
                            "claim_id": claim_id,
                            "event_type": "paid",
                            "at": paid_at,
                            "amount": paid_amount,
                            "denial_reason": None,
                        }
                    )
            else:
                paid_at = adjudicated_at + timedelta(
                    days=self._lag(self.config.claim_payment_lag_days)
                )
                claim_events.append(
                    {
                        "claim_id": claim_id,
                        "event_type": "adjusted",
                        "at": adjudicated_at,
                        "amount": write_off,
                        "denial_reason": None,
                    }
                )
                claim_events.append(
                    {
                        "claim_id": claim_id,
                        "event_type": "paid",
                        "at": paid_at,
                        "amount": paid_amount,
                        "denial_reason": None,
                    }
                )

            # Clip to the simulation horizon: no claim event after period.end.
            claim_events = [e for e in claim_events if e["at"] <= self._period_end_at]
            claim_events.sort(key=lambda e: e["at"])

            status = _EVENT_STATUS[claim_events[-1]["event_type"]] if claim_events else "submitted"

            claims.append(
                {
                    "claim_id": claim_id,
                    "encounter_id": enc["encounter_id"],
                    "patient_id": enc["patient_id"],
                    "provider_id": enc["provider_id"],
                    "plan_id": plan_id,
                    "total_charge": charge,
                    "allowed_amount": allowed,
                    "patient_responsibility": patient_responsibility,
                    "status": status,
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

            events.extend(claim_events)
            paid_event = next((e for e in claim_events if e["event_type"] == "paid"), None)
            if paid_event is not None:
                payments.append(
                    {
                        "payment_id": f"PAY_{len(payments):06d}",
                        "claim_id": claim_id,
                        "amount": paid_event["amount"],
                        "paid_at": paid_event["at"],
                    }
                )

        return {
            "claims": claims,
            "claim_lines": claim_lines,
            "claim_events": events,
            "payments": payments,
        }

    def _lag(self, spec: tuple[int, int]) -> int:
        lo, hi = spec
        return int(self.rng.integers(lo, hi + 1))

    def _clip(self, dt: datetime) -> datetime:
        return min(dt, self._period_end_at)

    def _denial_rate(self, plan_id: str | None, service: str) -> float:
        if plan_id is None:
            return self.config.claim_denial_rate
        key = self.config.plan_key(plan_id)
        if key is None:
            return self.config.claim_denial_rate
        table = self.config.claim_denial_rates.get(key)
        if table is None:
            return self.config.claim_denial_rate
        return table.get(service, self.config.claim_denial_rate)

    def _active_plan(self, covs: list[dict], on_date) -> str | None:
        for c in covs:
            if active_at(c, on_date):
                return c["plan_id"]
        return None
