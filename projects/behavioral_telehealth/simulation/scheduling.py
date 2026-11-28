from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timedelta

import numpy as np

from common.config.models import SimulationPeriod
from common.generators.base import Generator

from ..config.models import BehavioralTelehealthConfig


class SchedulingSimulation(Generator):
    """Simulates intake-to-appointment routing and the appointment lifecycle.

    For each completed intake, a scheduling request is created and routed
    against hard eligibility constraints (active coverage, an in-state license
    valid at request time, and plan network participation) and slot
    availability. Booked appointments then resolve to completed, cancelled, or
    no-show via a state machine.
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

    def run(
        self,
        intakes: list[dict],
        patients: list[dict],
        coverage: list[dict],
        licenses: list[dict],
        network: list[dict],
        slots: list[dict],
    ) -> dict:
        patient_state = {p["patient_id"]: p["state"] for p in patients}
        patient_plan = {c["patient_id"]: c["plan_id"] for c in coverage}

        licenses_by_provider: dict[str, list[dict]] = defaultdict(list)
        for lic in licenses:
            licenses_by_provider[lic["provider_id"]].append(lic)

        network_by_provider: dict[str, set[str]] = defaultdict(set)
        for n in network:
            network_by_provider[n["provider_id"]].add(n["plan_id"])

        slot_map = {s["slot_id"]: dict(s) for s in slots}
        available_by_provider: dict[str, list[dict]] = defaultdict(list)
        for s in slot_map.values():
            if s["status"] == "available":
                available_by_provider[s["provider_id"]].append(s)
        for provider_slots in available_by_provider.values():
            provider_slots.sort(key=lambda s: s["slot_start"])

        pointer: dict[str, int] = {}

        requests: list[dict] = []
        appointments: list[dict] = []
        history: list[dict] = []

        completed = sorted(
            (i for i in intakes if i["intake_status"] == "completed"),
            key=lambda i: i["completion_date"],
        )

        for intake in completed:
            patient_id = intake["patient_id"]
            request_date = intake["completion_date"]
            state = patient_state[patient_id]
            plan_id = patient_plan.get(patient_id)
            request_id = f"REQ_{len(requests):06d}"

            request = {
                "request_id": request_id,
                "intake_id": intake["intake_id"],
                "patient_id": patient_id,
                "state": state,
                "plan_id": plan_id,
                "service": intake["service_needed"],
                "requested_at": request_date,
            }

            if plan_id is None:
                request["disposition"] = "uninsured"
                requests.append(request)
                continue

            eligible = self._eligible_providers(
                state, plan_id, request_date, licenses_by_provider, network_by_provider
            )
            if not eligible:
                request["disposition"] = "no_eligible_provider"
                requests.append(request)
                continue

            slot = self._earliest_available(eligible, request_date, available_by_provider, pointer)
            if slot is None:
                request["disposition"] = "waitlisted"
                requests.append(request)
                continue

            slot["status"] = "booked"
            request["disposition"] = "booked"
            request["provider_id"] = slot["provider_id"]
            requests.append(request)

            appointment_id = f"APP_{len(appointments):06d}"
            final = self._outcome()
            appointments.append(
                {
                    "appointment_id": appointment_id,
                    "request_id": request_id,
                    "patient_id": patient_id,
                    "provider_id": slot["provider_id"],
                    "slot_id": slot["slot_id"],
                    "scheduled_start": slot["slot_start"],
                    "scheduled_end": slot["slot_end"],
                    "status": final,
                }
            )
            history.extend(self._status_history(appointment_id, request_date, slot, final))

        return {
            "scheduling_requests": requests,
            "appointments": appointments,
            "appointment_status_history": history,
            "slots": list(slot_map.values()),
        }

    def _eligible_providers(
        self,
        state: str,
        plan_id: str,
        request_date,
        licenses_by_provider: dict[str, list[dict]],
        network_by_provider: dict[str, set[str]],
    ) -> list[str]:
        eligible = []
        for provider_id, lics in licenses_by_provider.items():
            licensed = any(
                lic["state"] == state
                and lic["effective_date"] <= request_date <= lic["expiration_date"]
                for lic in lics
            )
            if not licensed:
                continue
            if plan_id not in network_by_provider.get(provider_id, set()):
                continue
            eligible.append(provider_id)
        return eligible

    def _earliest_available(
        self,
        eligible: list[str],
        request_date,
        available_by_provider: dict[str, list[dict]],
        pointer: dict[str, int],
    ) -> dict | None:
        min_start = datetime.combine(
            request_date + timedelta(days=self.config.scheduling_lead_days),
            time.min,
            tzinfo=self.period.tz,
        )
        best: dict | None = None
        for provider_id in eligible:
            lst = available_by_provider.get(provider_id, [])
            i = pointer.get(provider_id, 0)
            while i < len(lst):
                s = lst[i]
                if s["status"] != "available" or s["slot_start"] < min_start:
                    i += 1
                    continue
                break
            pointer[provider_id] = i
            if i >= len(lst):
                continue
            candidate = lst[i]
            if best is None or candidate["slot_start"] < best["slot_start"]:
                best = candidate
        return best

    def _outcome(self) -> str:
        r = self.rng.random()
        if r < self.config.no_show_rate:
            return "no_show"
        if r < self.config.no_show_rate + self.config.cancellation_rate:
            return "cancelled"
        return "completed"

    def _status_history(
        self, appointment_id: str, request_date, slot: dict, final: str
    ) -> list[dict]:
        scheduled_at = datetime.combine(request_date, time(12, 0), tzinfo=self.period.tz)
        rows = [{"appointment_id": appointment_id, "status": "scheduled", "at": scheduled_at}]
        if final == "cancelled":
            cancel_at = slot["slot_start"] - timedelta(days=int(self.rng.integers(1, 8)))
            rows.append({"appointment_id": appointment_id, "status": "cancelled", "at": cancel_at})
        else:
            rows.append(
                {"appointment_id": appointment_id, "status": final, "at": slot["slot_start"]}
            )
        return rows
