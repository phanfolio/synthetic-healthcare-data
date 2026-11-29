from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timedelta

import numpy as np

from common.config.models import SimulationPeriod
from common.generators.base import Generator

from ..config.models import BehavioralTelehealthConfig


def active_at(row: dict, on_date, end_key: str = "termination_date") -> bool:
    """True if an effective-dated row is active on ``on_date``.

    ``effective_date`` and the end bound are both treated as inclusive; a
    ``None`` bound is open-ended. Licenses pass ``end_key="expiration_date"``.
    """
    start = row.get("effective_date")
    end = row.get(end_key)
    return (start is None or on_date >= start) and (end is None or on_date <= end)


class SchedulingSimulation(Generator):
    """Simulates intake-to-appointment routing and the appointment lifecycle.

    For each completed intake, a scheduling request is created and routed
    against hard eligibility constraints (active coverage, an in-state license
    valid on the slot's date, and plan network participation valid on the
    slot's date) and slot availability. Providers are additionally constrained
    by their weekly appointment cap. Booked appointments then resolve to
    completed, cancelled, or no-show via a state machine; cancelled
    appointments release their slot.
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

        coverage_by_patient: dict[str, list[dict]] = defaultdict(list)
        for c in coverage:
            coverage_by_patient[c["patient_id"]].append(c)

        licenses_by_provider: dict[str, list[dict]] = defaultdict(list)
        for lic in licenses:
            licenses_by_provider[lic["provider_id"]].append(lic)

        network_by_provider: dict[str, list[dict]] = defaultdict(list)
        for n in network:
            network_by_provider[n["provider_id"]].append(n)

        slot_map: dict[str, dict] = {}
        for s in slots:
            s2 = dict(s)
            s2.setdefault("released_at", None)
            s2.setdefault("released_by_appointment_id", None)
            slot_map[s2["slot_id"]] = s2

        available_by_provider: dict[str, list[dict]] = defaultdict(list)
        for s in slot_map.values():
            if s["status"] == "available":
                available_by_provider[s["provider_id"]].append(s)
        for provider_slots in available_by_provider.values():
            provider_slots.sort(key=lambda s: s["slot_start"])

        provider_caps = {pid: self.config.provider_weekly_cap(pid) for pid in licenses_by_provider}

        pointer: dict[str, int] = {}
        weekly_booked: dict[tuple[str, int, int], int] = defaultdict(int)
        released: set[str] = set()

        requests: list[dict] = []
        appointments: list[dict] = []
        history: list[dict] = []
        slot_history: list[dict] = []

        completed = sorted(
            (i for i in intakes if i["intake_status"] == "completed"),
            key=lambda i: i["completion_date"],
        )

        for intake in completed:
            patient_id = intake["patient_id"]
            request_date = intake["completion_date"]
            state = patient_state[patient_id]
            covs = coverage_by_patient.get(patient_id, [])
            request_id = f"REQ_{len(requests):06d}"

            request = {
                "request_id": request_id,
                "intake_id": intake["intake_id"],
                "patient_id": patient_id,
                "state": state,
                "plan_id": self._active_plan(covs, request_date),
                "service": intake["service_needed"],
                "requested_at": request_date,
                "rejection_reasons": "",
            }

            slot = None
            if not covs:
                request["disposition"] = "uninsured"
                request["plan_id"] = None
                request["rejection_reasons"] = "no_coverage"
            else:
                slot, plan_id, reasons = self._find_slot(
                    state,
                    covs,
                    request_date,
                    licenses_by_provider,
                    network_by_provider,
                    available_by_provider,
                    pointer,
                    provider_caps,
                    weekly_booked,
                    released,
                )
                if slot is None:
                    request["plan_id"] = self._active_plan(covs, request_date)
                    request["rejection_reasons"] = ";".join(sorted(reasons))
                    if reasons == {"no_active_coverage"}:
                        request["disposition"] = "uninsured"
                    elif "no_available_slot" in reasons or "at_weekly_capacity" in reasons:
                        request["disposition"] = "waitlisted"
                    else:
                        request["disposition"] = "no_eligible_provider"
                else:
                    request["plan_id"] = plan_id
                    request["disposition"] = "booked"
                    request["provider_id"] = slot["provider_id"]
                    slot["status"] = "booked"
                    year, week, _ = slot["slot_start"].isocalendar()
                    weekly_booked[(slot["provider_id"], year, week)] += 1
                    slot_history.append(
                        {
                            "slot_id": slot["slot_id"],
                            "provider_id": slot["provider_id"],
                            "status": "booked",
                            "at": datetime.combine(request_date, time.min, tzinfo=self.period.tz),
                            "appointment_id": None,
                        }
                    )

            requests.append(request)

            if slot is None:
                continue

            appointment_id = f"APP_{len(appointments):06d}"
            final = self._outcome()
            cancel_at = None
            if final == "cancelled":
                cancel_at = self._cancel_at(request_date, slot)
                slot["status"] = "available"
                slot["released_at"] = cancel_at
                slot["released_by_appointment_id"] = appointment_id
                released.add(slot["slot_id"])
                slot_history.append(
                    {
                        "slot_id": slot["slot_id"],
                        "provider_id": slot["provider_id"],
                        "status": "released",
                        "at": cancel_at,
                        "appointment_id": appointment_id,
                    }
                )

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
            history.extend(
                self._status_history(appointment_id, request_date, slot, final, cancel_at)
            )

        return {
            "scheduling_requests": requests,
            "appointments": appointments,
            "appointment_status_history": history,
            "slots": list(slot_map.values()),
            "slot_status_history": slot_history,
        }

    def _find_slot(
        self,
        state: str,
        covs: list[dict],
        request_date,
        licenses_by_provider: dict[str, list[dict]],
        network_by_provider: dict[str, list[dict]],
        available_by_provider: dict[str, list[dict]],
        pointer: dict[str, int],
        provider_caps: dict[str, int],
        weekly_booked: dict[tuple[str, int, int], int],
        released: set[str],
    ) -> tuple[dict | None, str | None, set[str]]:
        min_start = datetime.combine(
            request_date + timedelta(days=self.config.scheduling_lead_days),
            time.min,
            tzinfo=self.period.tz,
        )
        min_date = min_start.date()
        plan_at_request = self._active_plan(covs, min_date)

        reasons: set[str] = set()
        best: dict | None = None
        best_plan: str | None = None

        for provider_id, lics in licenses_by_provider.items():
            lst = available_by_provider.get(provider_id, [])
            if not lst:
                continue

            # Coarse, request-dependent eligibility filters (necessary, not
            # sufficient). These avoid scanning a provider that cannot be
            # eligible on any future slot date.
            lic_possible = any(
                lic["state"] == state
                and lic["expiration_date"] >= min_date
                and lic["effective_date"] <= self.period.end
                for lic in lics
            )
            if not lic_possible:
                reasons.add("not_licensed_in_state")
                continue

            if plan_at_request is not None:
                net_possible = any(
                    n["plan_id"] == plan_at_request
                    and (n["termination_date"] is None or n["termination_date"] >= min_date)
                    and n["effective_date"] <= self.period.end
                    for n in network_by_provider.get(provider_id, [])
                )
                if not net_possible:
                    reasons.add("not_in_network")
                    continue

            # Advance the persistent pointer only past slots that are globally
            # unavailable (released, booked, or before the lead-time floor).
            # Slots that fail a per-request constraint must not be skipped
            # permanently: they may be valid for a later request.
            i = pointer.get(provider_id, 0)
            while i < len(lst) and (
                lst[i]["slot_id"] in released
                or lst[i]["status"] != "available"
                or lst[i]["slot_start"] < min_start
            ):
                i += 1
            pointer[provider_id] = i

            if i >= len(lst):
                reasons.add("no_available_slot")
                continue

            cap = provider_caps.get(provider_id)
            j = i
            found = False
            while j < len(lst):
                s = lst[j]
                if (
                    s["slot_id"] in released
                    or s["status"] != "available"
                    or s["slot_start"] < min_start
                ):
                    j += 1
                    continue
                on_date = s["slot_start"].date()

                if not any(
                    lic["state"] == state and active_at(lic, on_date, end_key="expiration_date")
                    for lic in lics
                ):
                    reasons.add("not_licensed_in_state")
                    j += 1
                    continue

                plan_id = self._active_plan(covs, on_date)
                if plan_id is None:
                    reasons.add("no_active_coverage")
                    j += 1
                    continue

                if not any(
                    n["plan_id"] == plan_id and active_at(n, on_date)
                    for n in network_by_provider.get(provider_id, [])
                ):
                    reasons.add("not_in_network")
                    j += 1
                    continue

                if cap is not None:
                    year, week, _ = s["slot_start"].isocalendar()
                    if weekly_booked.get((provider_id, year, week), 0) >= cap:
                        reasons.add("at_weekly_capacity")
                        j += 1
                        continue

                found = True
                break

            if not found:
                continue

            candidate = lst[j]
            if best is None or candidate["slot_start"] < best["slot_start"]:
                best = candidate
                best_plan = self._active_plan(covs, candidate["slot_start"].date())

        return best, best_plan, reasons

    def _active_plan(self, covs: list[dict], on_date) -> str | None:
        for c in covs:
            if active_at(c, on_date):
                return c["plan_id"]
        return None

    def _outcome(self) -> str:
        r = self.rng.random()
        if r < self.config.no_show_rate:
            return "no_show"
        if r < self.config.no_show_rate + self.config.cancellation_rate:
            return "cancelled"
        return "completed"

    def _cancel_at(self, request_date, slot: dict) -> datetime:
        scheduled_at = datetime.combine(request_date, time.min, tzinfo=self.period.tz)
        slot_start = slot["slot_start"]
        span = (slot_start - scheduled_at).total_seconds()
        frac = float(self.rng.random())
        return scheduled_at + timedelta(seconds=span * frac)

    def _status_history(
        self,
        appointment_id: str,
        request_date,
        slot: dict,
        final: str,
        cancel_at: datetime | None,
    ) -> list[dict]:
        scheduled_at = datetime.combine(request_date, time.min, tzinfo=self.period.tz)
        rows = [{"appointment_id": appointment_id, "status": "scheduled", "at": scheduled_at}]
        if final == "cancelled":
            rows.append({"appointment_id": appointment_id, "status": "cancelled", "at": cancel_at})
        else:
            rows.append(
                {"appointment_id": appointment_id, "status": final, "at": slot["slot_start"]}
            )
        return rows
