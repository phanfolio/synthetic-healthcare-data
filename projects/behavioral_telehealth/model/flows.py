"""Telehealth flows on the day-stepped engine (PLAN §6.T.2, M4-2 … M4-9).

Day start publishes the rolling slot horizon (M4-4, indexed availability),
draws state referrals (M4-3), advances intakes, routes open requests with
the eligibility caches, and fires reminders. Day-of handlers resolve
appointments (no-show/cancel/complete), open encounters, drive follow-ups,
and walk claims through adjudication, remits, statements and write-offs
(M4-7). Warm-start panel follow-ups arrive from day 0 (D-2).
"""

from __future__ import annotations

import hashlib
from datetime import date, time, timedelta
from typing import Any

from common.simulation.kernel import (
    PRIORITY_ARRIVAL,
)
from common.utilities.ids import IdAllocator
from common.utilities.money import to_cents

from ..catalog import ID_PREFIXES
from .core import (
    APPOINTMENTS,
    CLAIMS,
    COVERAGE,
    FOLLOWUPS,
    INTAKES,
    OPEN_BY_PROVIDER,
    PATIENTS,
    REMIT_DUE,
    REQUESTS,
    SLOTS,
    WAITLIST,
    WEEK_BOOKED,
    Population,
    _dt,
    block_slot,
    book_slot,
    capacity_row,
    publish_slots_for_day,
    release_slot,
    shortage_key,
    shortage_providers,
    unbook_week,
    week_is_full,
)

US = 1_000_000
WEEK = timedelta(days=7)


def _alloc(ctx: Any, entity: str) -> IdAllocator:
    return IdAllocator(ctx.state.counters, entity, ID_PREFIXES[entity])


class TelehealthFlows:
    """All telehealth hooks and handlers, closed over the model config."""

    def __init__(self, params: dict[str, Any], population: Population) -> None:
        self.params = params
        self.population = population

    @property
    def demand(self) -> dict[str, Any]:
        return self.params["demand"]

    # ------------------------------------------------------------------
    # Day start

    def on_day_start(self, ctx: Any) -> None:
        # ADR-004 hygiene: slots whose start has passed are no longer needed
        # by future processing (their appointments resolve at their day end);
        # without this prune the state store grows ~1.7k entries/day forever
        # and every checkpoint serializes it (checkpoint-size budget §9.6).
        day_start_us = ctx.day_start_us
        slots = ctx.state.meta[SLOTS]
        for sid in [s for s, v in slots.items() if v["start_us"] < day_start_us]:
            slot = slots.pop(sid)
            ctx.state.meta[OPEN_BY_PROVIDER].get(slot["provider_id"], {}).pop(sid, None)
        # Weekly-cap counters for weeks that ended before today are dead weight.
        week_floor = (ctx.day - timedelta(days=ctx.day.weekday())).isoformat()
        booked_weeks = ctx.state.meta.setdefault(WEEK_BOOKED, {})
        for key in [k for k in booked_weeks if k.rsplit("|", 1)[1] < week_floor]:
            del booked_weeks[key]
        self._apply_provider_shortage(ctx)
        self._publish_slot_horizon(ctx)
        self._draw_referrals(ctx)
        self._route_open_requests(ctx)
        self._route_waitlist(ctx)
        self._open_due_followups(ctx)
        self._send_reminders(ctx)
        self._process_claim_lifecycle(ctx)
        self._expire_stale_requests(ctx)

    def _apply_provider_shortage(self, ctx: Any) -> None:
        """``provider_shortage``: affected providers drop out of the scenario window.

        Open slots inside the window are blocked, booked appointments inside it are
        cancelled by the provider and the patients re-enter routing as new requests
        (new slots are skipped at publish time, see ``publish_slots_for_day``).
        """
        for spec in ctx.run.scenarios:
            if spec.kind != "provider_shortage" or not spec.active_on(ctx.day):
                continue
            affected = shortage_providers(ctx, spec)
            logged = ctx.state.meta.setdefault("shortage_logged", [])
            if shortage_key(spec) not in logged:
                logged.append(shortage_key(spec))
                for provider_id in affected:
                    ctx.emit(
                        "latent/provider_shortage",
                        {
                            "scenario": spec.name,
                            "provider_id": provider_id,
                            "window_start": spec.start,
                            "window_end": spec.end,
                            "magnitude": spec.magnitude,
                        },
                    )
            lo = int(ctx.local_dt(spec.start, time(0, 0)).timestamp() * US)
            hi = (
                int(ctx.local_dt(spec.end + timedelta(days=1), time(0, 0)).timestamp() * US)
                if spec.end is not None
                else None
            )
            members = set(affected)
            for provider_id in affected:
                open_slots = ctx.state.meta[OPEN_BY_PROVIDER].get(provider_id, {})
                for sid, start_us in sorted(open_slots.items()):
                    if start_us >= lo and (hi is None or start_us < hi):
                        block_slot(ctx, sid)
            for appointment in list(ctx.state.meta[APPOINTMENTS].values()):
                if (
                    appointment["provider_id"] not in members
                    or appointment["status"] != "scheduled"
                ):
                    continue
                if appointment["start_us"] >= lo and (hi is None or appointment["start_us"] < hi):
                    self._cancel_for_provider(ctx, appointment)

    def _cancel_for_provider(self, ctx: Any, appointment: dict[str, Any]) -> None:
        """Provider-side cancellation; the patient re-enters routing (re-engagement)."""
        now = ctx.now
        provider = ctx.state.meta["providers"][appointment["provider_id"]]
        slot = ctx.state.meta[SLOTS].get(appointment["slot_id"])
        end_us = slot["end_us"] if slot else appointment["start_us"] + 30 * 60 * US
        appointment["status"] = "cancelled_provider"
        ctx.emit(
            "appointment_event",
            {
                "appointment_event_id": _alloc(ctx, "appointment_event").next_id(),
                "appointment_id": appointment["appointment_id"],
                "event_type": "cancelled_provider",
                "occurred_at": now,
                "recorded_at": now,
            },
        )
        ctx.emit(
            "appointment",
            {
                "appointment_id": appointment["appointment_id"],
                "request_id": appointment["request_id"],
                "offer_id": appointment.get("offer_id"),
                "patient_id": appointment["patient_id"],
                "provider_id": appointment["provider_id"],
                "slot_id": appointment["slot_id"],
                "visit_type": appointment["visit_type"],
                "modality": "video",
                "scheduled_start": _dt(appointment["start_us"]),
                "scheduled_end": _dt(end_us),
                "patient_timezone": provider["tz_patient"],
                "provider_timezone": provider["timezone"],
                "status": "cancelled_provider",
                "reschedule_count": 0,
                "reschedule_of_appointment_id": None,
                "source_created_at": _dt(appointment.get("booked_us", ctx.now_us)),
                "source_updated_at": now,
            },
        )
        block_slot(ctx, appointment["slot_id"])
        unbook_week(ctx, appointment["provider_id"], appointment["start_us"])
        ctx.emit(
            "outreach_event",
            {
                "outreach_event_id": _alloc(ctx, "outreach_event").next_id(),
                "kind": "re_engagement",
                "patient_id": appointment["patient_id"],
                "appointment_id": appointment["appointment_id"],
                "request_id": None,
                "delivered_at": now,
                "responded_at": None,
                "occurred_at": now,
                "recorded_at": now,
            },
        )
        patient = ctx.state.meta[PATIENTS].get(appointment["patient_id"], {})
        self._open_scheduling_request(
            ctx,
            patient_id=appointment["patient_id"],
            state=patient.get("state", provider["home_state"]),
            plan_id=appointment["plan_id"],
            service=appointment["service"],
            request_type="follow_up",
            intake_id=None,
            continuity_provider=None,
            earliest=ctx.day,
        )
        del ctx.state.meta[APPOINTMENTS][appointment["appointment_id"]]

    def _publish_slot_horizon(self, ctx: Any) -> None:
        """Rolling horizon: publish slots for day + horizon days (M4-4)."""
        horizon = self.params["scheduling"]["rolling_horizon_days"]
        target = ctx.day + timedelta(days=horizon)
        if target.weekday() == 0:
            # The horizon edge enters a new week: publish its capacity row first.
            for provider_id in ctx.state.meta["providers"]:
                ctx.emit("provider_capacity", capacity_row(ctx, provider_id, target, self.params))
        for provider_id in ctx.state.meta["providers"]:
            publish_slots_for_day(ctx, provider_id, target, self.params)

    def _draw_referrals(self, ctx: Any) -> None:
        """Per-state Poisson referrals; warm panel follow-ups (M4-3)."""
        mult = {
            "demand_surge": 0.0,
        }
        surge = 1.0
        for spec in ctx.run.scenarios:
            if spec.kind == "demand_surge" and spec.active_on(ctx.day):
                surge *= 1.0 + spec.magnitude
        del mult
        monthly = self.demand["monthly_factors"][ctx.day.month - 1]
        weekday = self.demand["weekday_factors"][ctx.day.weekday()]
        for state_code, lam in self.demand["referrals_per_day"].items():
            gen = ctx.keyed("bt.referrals", state_code, ctx.day.toordinal())
            count = int(gen.poisson(lam * monthly * weekday * surge))
            for i in range(count):
                self._new_referral(ctx, state_code, i)

    def _new_referral(self, ctx: Any, state_code: str, index: int) -> None:
        gen = ctx.keyed("bt.referral", state_code, ctx.day.toordinal(), index)
        source = str(
            gen.choice(
                ["self", "provider_referral", "insurance_directory", "partner"],
                p=[0.4, 0.3, 0.15, 0.15],
            )
        )
        plans = [p["plan_id"] for p in self.params["plans_rows"]]
        plan_id = str(gen.choice(plans))
        patient = self.population.new_patient(ctx, state_code, plan_id)
        ctx.emit("patient", patient)
        referral_id = _alloc(ctx, "referral").next_id()
        now_us = ctx.at_local(int(gen.integers(8, 20)), int(gen.integers(60) % 60))
        ctx.emit(
            "referral",
            {
                "referral_id": referral_id,
                "patient_id": patient["patient_id"],
                "referral_source": source,
                "referral_partner_id": None,
                "campaign_id": None,
                "referred_at": _dt(now_us),
                "source_created_at": _dt(now_us),
                "source_updated_at": _dt(now_us),
            },
        )
        # Intake episode starts same day.
        intake_id = _alloc(ctx, "intake").next_id()
        started_us = now_us + int(gen.integers(0, 4 * 3600)) * US
        ctx.track("intake", intake_id)
        ctx.emit(
            "intake",
            {
                "intake_id": intake_id,
                "patient_id": patient["patient_id"],
                "referral_id": referral_id,
                "started_at": _dt(started_us),
                "completion_at": None,
                "status": "in_progress",
                "disposition": None,
                "source_created_at": _dt(started_us),
                "source_updated_at": _dt(started_us),
            },
        )
        ctx.state.meta[INTAKES][intake_id] = {
            "intake_id": intake_id,
            "patient_id": patient["patient_id"],
            "state": state_code,
            "plan_id": plan_id,
            "started_us": started_us,
            "source": source,
            "completed": False,
        }
        self._emit_intake_event(ctx, intake_id, "step_started", "demographics", started_us)
        # Steps advance on events within the day.
        self._schedule_intake_step(ctx, intake_id, "insurance", started_us)

    def _emit_intake_event(
        self, ctx: Any, intake_id: str, event_type: str, step: str, occurred_us: int
    ) -> None:
        ctx.emit(
            "intake_event",
            {
                "intake_event_id": _alloc(ctx, "intake_event").next_id(),
                "intake_id": intake_id,
                "event_type": event_type,
                "step": step,
                "occurred_at": _dt(occurred_us),
                "recorded_at": _dt(occurred_us),
            },
        )

    def _schedule_intake_step(self, ctx: Any, intake_id: str, step: str, from_us: int) -> None:
        gen = ctx.keyed("bt.intake.step", intake_id, step)
        minutes = int(gen.integers(5, 90))
        ctx.schedule(
            from_us + minutes * 60 * US,
            PRIORITY_ARRIVAL,
            "bt.intake_step",
            key=intake_id,
            payload={"step": step},
        )

    def on_intake_step(self, ctx: Any, event: Any) -> None:
        payload = event.payload_dict()
        step = str(payload["step"])
        intake = ctx.state.meta[INTAKES].get(event.key)
        if intake is None or intake["completed"]:
            return
        gen = ctx.keyed("bt.intake", event.key, step)
        # Abandonment hazard by step and source (M4-3 friction).
        base = self.params["intake"]["abandonment_by_step"][step]
        source_boost = (
            self.params["intake"]["abandonment_source_boost"]
            if intake["source"] in ("self", "partner")
            else 1.0
        )
        if gen.random() < base * source_boost:
            self._emit_intake_event(ctx, event.key, "abandoned", step, ctx.now_us)
            now = ctx.now
            ctx.emit(
                "intake",
                {
                    "intake_id": event.key,
                    "patient_id": intake["patient_id"],
                    "referral_id": None,
                    "started_at": _dt(intake["started_us"]),
                    "completion_at": None,
                    "status": "abandoned",
                    "disposition": None,
                    "source_created_at": _dt(intake["started_us"]),
                    "source_updated_at": now,
                },
            )
            ctx.transition("intake", event.key, "abandoned")
            del ctx.state.meta[INTAKES][event.key]
            return
        self._emit_intake_event(ctx, event.key, "step_completed", step, ctx.now_us)
        if step == "insurance":
            self._eligibility_check(ctx, intake)
            self._schedule_intake_step(ctx, event.key, "clinical", ctx.now_us)
        elif step == "clinical":
            self._schedule_intake_step(ctx, event.key, "scheduling", ctx.now_us)
        elif step == "scheduling":
            # Intake completes; questionnaire; scheduling request opens.
            self._complete_intake(ctx, intake)

    def _eligibility_check(self, ctx: Any, intake: dict[str, Any]) -> None:
        request_id = _alloc(ctx, "eligibility_request").next_id()
        now_us = ctx.now_us
        ctx.emit(
            "eligibility_request",
            {
                "eligibility_request_id": request_id,
                "patient_id": intake["patient_id"],
                "plan_id": intake["plan_id"],
                "appointment_id": None,
                "trigger": "intake_step",
                "occurred_at": _dt(now_us),
                "recorded_at": _dt(now_us),
            },
        )
        outage = 1.0
        for spec in ctx.run.scenarios:
            if spec.kind == "eligibility_api_outage" and spec.active_on(ctx.day):
                outage = 1.0 + spec.magnitude
        gen = ctx.keyed("bt.eligibility", intake["intake_id"])
        error_rate = min(self.params["eligibility"]["error_timeout_rate"] * outage, 0.9)
        status = str(
            gen.choice(
                ["active", "inactive", "not_found", "error_timeout"],
                p=[0.85, 0.05, 0.02, error_rate * 8],
            )
            if False
            else (
                "error_timeout"
                if gen.random() < error_rate
                else str(gen.choice(["active", "inactive", "not_found"], p=[0.93, 0.05, 0.02]))
            )
        )
        latency = int(gen.integers(80, 2500))
        copay = self.params["eligibility"]["copay_default"]
        deductible_remaining = round(float(gen.uniform(0, 1500)), 2)
        response_id = _alloc(ctx, "eligibility_response").next_id()
        ctx.emit(
            "eligibility_response",
            {
                "eligibility_response_id": response_id,
                "eligibility_request_id": request_id,
                "status": status,
                "copay": copay,
                "copay_cents": to_cents(copay),
                "coinsurance": 0.2,
                "deductible_remaining": deductible_remaining,
                "deductible_remaining_cents": to_cents(deductible_remaining),
                "auth_required": gen.random() < 0.3,
                "coverage_effective_date": ctx.day - timedelta(days=30),
                "coverage_active": status == "active",
                "latency_ms": latency,
                "occurred_at": _dt(now_us),
                "recorded_at": _dt(now_us),
            },
        )
        intake["eligibility"] = status

    def _complete_intake(self, ctx: Any, intake: dict[str, Any]) -> None:
        if intake.get("eligibility") in ("inactive", "not_found", "error_timeout"):
            # Failed verification: retry once, else abandon (M4-3 AC).
            if intake.get("retried"):
                self._emit_intake_event(
                    ctx, intake["intake_id"], "abandoned", "insurance", ctx.now_us
                )
                ctx.emit(
                    "intake",
                    {
                        "intake_id": intake["intake_id"],
                        "patient_id": intake["patient_id"],
                        "referral_id": None,
                        "started_at": _dt(intake["started_us"]),
                        "completion_at": None,
                        "status": "abandoned",
                        "disposition": None,
                        "source_created_at": _dt(intake["started_us"]),
                        "source_updated_at": ctx.now,
                    },
                )
                ctx.transition("intake", intake["intake_id"], "abandoned")
                del ctx.state.meta[INTAKES][intake["intake_id"]]
                return
            intake["retried"] = True
            self._emit_intake_event(ctx, intake["intake_id"], "resumed", "insurance", ctx.now_us)
            self._eligibility_check(ctx, intake)
            self._schedule_intake_step(ctx, intake["intake_id"], "scheduling", ctx.now_us)
            return
        gen = ctx.keyed("bt.questionnaire", intake["intake_id"])
        service = str(gen.choice(["medication_management", "therapy"], p=[0.55, 0.45]))
        ctx.emit(
            "intake_questionnaire",
            {
                "intake_questionnaire_id": _alloc(ctx, "intake_questionnaire").next_id(),
                "intake_id": intake["intake_id"],
                "presenting_concerns": '["anxiety", "depression"]',
                "phq9_score": int(gen.integers(0, 24)),
                "gad7_score": int(gen.integers(0, 18)),
                "substance_use_flag": bool(gen.random() < 0.08),
                "service_needed": service,
                "modality_preference": str(gen.choice(["video", "phone"], p=[0.8, 0.2])),
                "age_group": "adult",
                "source_created_at": ctx.now,
                "source_updated_at": ctx.now,
            },
        )
        ctx.emit(
            "intake",
            {
                "intake_id": intake["intake_id"],
                "patient_id": intake["patient_id"],
                "referral_id": None,
                "started_at": _dt(intake["started_us"]),
                "completion_at": ctx.now,
                "status": "completed",
                "disposition": "routed",
                "source_created_at": _dt(intake["started_us"]),
                "source_updated_at": ctx.now,
            },
        )
        ctx.transition("intake", intake["intake_id"], "completed")
        del ctx.state.meta[INTAKES][intake["intake_id"]]
        self._open_scheduling_request(
            ctx,
            patient_id=intake["patient_id"],
            state=intake["state"],
            plan_id=intake["plan_id"],
            service=service,
            request_type="new_patient",
            intake_id=intake["intake_id"],
            continuity_provider=None,
            earliest=ctx.day + timedelta(days=1),
        )

    def _open_scheduling_request(
        self,
        ctx: Any,
        *,
        patient_id: str,
        state: str,
        plan_id: str,
        service: str,
        request_type: str,
        intake_id: str | None,
        continuity_provider: str | None,
        earliest: date,
    ) -> None:
        request_id = _alloc(ctx, "scheduling_request").next_id()
        now_us = ctx.now_us
        ctx.track("scheduling_request", request_id)
        row = {
            "request_id": request_id,
            "patient_id": patient_id,
            "state": state,
            "plan_id": plan_id,
            "service": service,
            "request_type": request_type,
            "intake_id": intake_id,
            "continuity_provider": continuity_provider,
            "earliest": earliest.isoformat(),
            "opened_us": now_us,
            "waitlist": False,
            "attempts": 0,
        }
        ctx.emit(
            "scheduling_request",
            {
                "request_id": request_id,
                "intake_id": intake_id,
                "patient_id": patient_id,
                "request_type": request_type,
                "service": service,
                "state": state,
                "plan_id": plan_id,
                "continuity_provider_id": continuity_provider,
                "earliest_date": earliest,
                "latest_date": None,
                "requested_at": _dt(now_us),
                "status": "open",
                "source_created_at": _dt(now_us),
                "source_updated_at": _dt(now_us),
            },
        )
        ctx.state.meta[REQUESTS][request_id] = row

    # ------------------------------------------------------------------
    # Routing (M4-4): hard constraints + top-K candidates + offers

    def _route_open_requests(self, ctx: Any) -> None:
        for request in list(ctx.state.meta[REQUESTS].values()):
            if request["waitlist"]:
                continue
            self._route_request(ctx, request)

    def _route_waitlist(self, ctx: Any) -> None:
        for entry in list(ctx.state.meta[WAITLIST].values()):
            row = ctx.state.meta[REQUESTS].get(entry["request_id"])
            if row is None:
                continue
            self._route_request(ctx, row, from_waitlist=True)

    def _route_request(
        self, ctx: Any, request: dict[str, Any], from_waitlist: bool = False
    ) -> None:
        """Evaluate hard constraints at ``now`` and offer the best candidate."""
        patient_id = request["patient_id"]
        state_code = request["state"]
        plan_id = request["plan_id"] or ctx.state.meta[COVERAGE].get(patient_id, "")
        service = request["service"]
        filters = {
            "not_licensed": 0,
            "not_in_network": 0,
            "coverage_inactive": 0,
            "service_out_of_scope": 0,
            "not_accepting_new": 0,
            "no_open_slot": 0,
            "at_weekly_cap": 0,
        }
        candidates: list[tuple[str, str, float, bool, bool, int]] = []
        policy = "v1"
        for spec in ctx.run.scenarios:
            if spec.kind == "routing_policy_change" and spec.active_on(ctx.day):
                policy = "v2"
        for provider_id, _provider in ctx.state.meta["providers"].items():
            licenses = ctx.state.meta["licenses"].get(provider_id, {})
            if state_code not in licenses:
                filters["not_licensed"] += 1
                continue
            eff, exp = licenses[state_code]
            if not (eff <= ctx.day.isoformat() <= exp):
                filters["not_licensed"] += 1
                continue
            network_eff = ctx.state.meta["network"].get(provider_id, {}).get(plan_id)
            if network_eff is None or network_eff > ctx.day.isoformat():
                filters["not_in_network"] += 1
                continue
            if service not in ctx.state.meta["provider_services"].get(provider_id, []):
                filters["service_out_of_scope"] += 1
                continue
            if request["request_type"] == "new_patient" and not ctx.state.meta["accepting_new"].get(
                provider_id, False
            ):
                filters["not_accepting_new"] += 1
                continue
            open_slots = ctx.state.meta[OPEN_BY_PROVIDER].get(provider_id, {})
            earliest_us = int(
                (ctx.local_dt(date.fromisoformat(request["earliest"]), time(0, 0))).timestamp() * US
            )
            matching = sorted(
                (
                    (slot_id, start_us)
                    for slot_id, start_us in open_slots.items()
                    if start_us >= earliest_us
                ),
                key=lambda pair: pair[1],
            )
            if not matching:
                filters["no_open_slot"] += 1
                continue
            # Weekly cap: first matching slot whose provider-week still has room.
            open_choice = next(
                ((sid, st) for sid, st in matching if not week_is_full(ctx, provider_id, st)),
                None,
            )
            if open_choice is None:
                filters["at_weekly_cap"] += 1
                continue
            slot_id, start_us = open_choice
            wait_hours = (start_us - ctx.now_us) / 3.6e9
            same_provider = request["continuity_provider"] == provider_id
            candidates.append((slot_id, provider_id, wait_hours, False, same_provider, 0))
        decision_id = _alloc(ctx, "routing_decision").next_id()
        request["attempts"] += 1
        zero_reason = None
        if not candidates:
            zero_reason = (
                "not_licensed"
                if filters["not_licensed"]
                else "not_in_network"
                if filters["not_in_network"]
                else "no_open_slot"
            )
        # v2 prefers continuity; v1 keeps earliest-feasible.
        if policy == "v2":
            candidates.sort(key=lambda c: (not c[5], c[2]))
        else:
            candidates.sort(key=lambda c: (c[2], not c[5]))
        ctx.emit(
            "routing_decision",
            {
                "decision_id": decision_id,
                "request_id": request["request_id"],
                "evaluated_at": ctx.now,
                "policy_version": policy,
                "candidate_count": len(candidates),
                "filtered_not_licensed": filters["not_licensed"],
                "filtered_not_in_network": filters["not_in_network"],
                "filtered_coverage_inactive": filters["coverage_inactive"],
                "filtered_scope": filters["service_out_of_scope"],
                "filtered_capacity": filters["not_accepting_new"] + filters["at_weekly_cap"],
                "filtered_no_open_slot": filters["no_open_slot"],
                "zero_candidate_reason": zero_reason,
                "recorded_at": ctx.now,
            },
        )
        for rank, (slot_id, provider_id, wait_hours, _pref, same, _load) in enumerate(
            candidates[:10], start=1
        ):
            ctx.emit(
                "routing_candidate",
                {
                    "routing_candidate_id": _alloc(ctx, "routing_candidate").next_id(),
                    "decision_id": decision_id,
                    "slot_id": slot_id,
                    "provider_id": provider_id,
                    "rank": rank,
                    "wait_hours": round(wait_hours, 3),
                    "preference_match": False,
                    "same_provider": same,
                    "provider_active_load": ctx.state.counters.get(f"load_{provider_id}", 0),
                    "recorded_at": ctx.now,
                },
            )
        if candidates:
            slot_id, provider_id, _wait, _pref, _same, _load = candidates[0]
            self._offer(ctx, request, decision_id, slot_id, provider_id)
        elif not from_waitlist:
            # Waitlist entry (M4-4).
            waitlist_entry_id = _alloc(ctx, "waitlist_entry").next_id()
            ctx.emit(
                "waitlist_entry",
                {
                    "waitlist_entry_id": waitlist_entry_id,
                    "request_id": request["request_id"],
                    "patient_id": patient_id,
                    "entered_at": ctx.now,
                    "desired_earliest": date.fromisoformat(request["earliest"]),
                    "desired_latest": None,
                    "exit_at": None,
                    "exit_reason": None,
                    "source_created_at": ctx.now,
                    "source_updated_at": ctx.now,
                },
            )
            ctx.state.meta[WAITLIST][request["request_id"]] = {
                "waitlist_entry_id": waitlist_entry_id,
                "request_id": request["request_id"],
            }
            request["waitlist"] = True

    def _offer(
        self, ctx: Any, request: dict[str, Any], decision_id: str, slot_id: str, provider_id: str
    ) -> None:
        slot = ctx.state.meta[SLOTS][slot_id]
        offer_id = _alloc(ctx, "appointment_offer").next_id()
        now_us = ctx.now_us
        patient = ctx.state.meta[PATIENTS].get(request["patient_id"], {})
        gen = ctx.keyed("bt.offer", offer_id)
        channel = str(gen.choice(["sms", "email", "phone"], p=[0.5, 0.3, 0.2]))
        ctx.emit(
            "appointment_offer",
            {
                "offer_id": offer_id,
                "decision_id": decision_id,
                "slot_id": slot_id,
                "patient_id": request["patient_id"],
                "offered_at": _dt(now_us),
                "channel": channel,
                "response": None,
                "responded_at": None,
                "decline_reason": None,
                "source_created_at": _dt(now_us),
                "source_updated_at": _dt(now_us),
            },
        )
        # Latent acceptance model (M4-5): wait days, preference, continuity.
        wait_days = (slot["start_us"] - now_us) / 8.64e10
        accept_p = patient.get("accept_base", 0.5)
        accept_p *= max(0.4, 1.0 - wait_days / 45.0)
        if request.get("continuity_provider") == provider_id:
            accept_p += 0.2
        accepted = gen.random() < min(accept_p, 0.95)
        responded_us = now_us + int(gen.integers(30, 6 * 3600)) * US
        if accepted:
            self._book_from_offer(
                ctx, request, offer_id, decision_id, slot, provider_id, responded_us
            )
        else:
            decline = str(
                gen.choice(
                    ["too_far", "wait_time_preference", "provider_preference", "time_conflict"],
                    p=[0.3, 0.25, 0.2, 0.25],
                )
            )
            ctx.emit(
                "appointment_offer",
                {
                    "offer_id": offer_id,
                    "decision_id": decision_id,
                    "slot_id": slot_id,
                    "patient_id": request["patient_id"],
                    "offered_at": _dt(now_us),
                    "channel": channel,
                    "response": "declined",
                    "responded_at": _dt(responded_us),
                    "decline_reason": decline,
                    "source_created_at": _dt(now_us),
                    "source_updated_at": _dt(responded_us),
                },
            )
            request["attempts"] += 1
            # Try the next candidate tomorrow (re-route) or waitlist.
            if request["attempts"] >= 3 and request["request_id"] not in ctx.state.meta[WAITLIST]:
                waitlist_entry_id = _alloc(ctx, "waitlist_entry").next_id()
                ctx.emit(
                    "waitlist_entry",
                    {
                        "waitlist_entry_id": waitlist_entry_id,
                        "request_id": request["request_id"],
                        "patient_id": request["patient_id"],
                        "entered_at": ctx.now,
                        "desired_earliest": date.fromisoformat(request["earliest"]),
                        "desired_latest": None,
                        "exit_at": None,
                        "exit_reason": None,
                        "source_created_at": ctx.now,
                        "source_updated_at": ctx.now,
                    },
                )
                ctx.state.meta[WAITLIST][request["request_id"]] = {
                    "waitlist_entry_id": waitlist_entry_id,
                    "request_id": request["request_id"],
                }
                request["waitlist"] = True

    def _book_from_offer(
        self,
        ctx: Any,
        request: dict[str, Any],
        offer_id: str,
        decision_id: str,
        slot: dict[str, Any],
        provider_id: str,
        responded_us: int,
    ) -> None:
        appointment_id = _alloc(ctx, "appointment").next_id()
        ctx.track("appointment", appointment_id)
        book_slot(ctx, slot["slot_id"])
        ctx.state.counters[f"load_{provider_id}"] = (
            ctx.state.counters.get(f"load_{provider_id}", 0) + 1
        )
        now = _dt(responded_us)
        ctx.emit(
            "appointment_offer",
            {
                "offer_id": offer_id,
                "decision_id": decision_id,
                "slot_id": slot["slot_id"],
                "patient_id": request["patient_id"],
                "offered_at": now,
                "channel": "sms",
                "response": "accepted",
                "responded_at": now,
                "decline_reason": None,
                "source_created_at": now,
                "source_updated_at": now,
            },
        )
        provider = ctx.state.meta["providers"][provider_id]
        ctx.emit(
            "appointment",
            {
                "appointment_id": appointment_id,
                "request_id": request["request_id"],
                "offer_id": offer_id,
                "patient_id": request["patient_id"],
                "provider_id": provider_id,
                "slot_id": slot["slot_id"],
                "visit_type": slot["visit_type"],
                "modality": "video",
                "scheduled_start": _dt(slot["start_us"]),
                "scheduled_end": _dt(slot["end_us"]),
                "patient_timezone": provider["tz_patient"],
                "provider_timezone": provider["timezone"],
                "status": "scheduled",
                "reschedule_count": 0,
                "reschedule_of_appointment_id": None,
                "source_created_at": now,
                "source_updated_at": now,
            },
        )
        ctx.emit(
            "appointment_event",
            {
                "appointment_event_id": _alloc(ctx, "appointment_event").next_id(),
                "appointment_id": appointment_id,
                "event_type": "scheduled",
                "occurred_at": now,
                "recorded_at": now,
            },
        )
        ctx.state.meta[APPOINTMENTS][appointment_id] = {
            "appointment_id": appointment_id,
            "request_id": request["request_id"],
            "patient_id": request["patient_id"],
            "provider_id": provider_id,
            "slot_id": slot["slot_id"],
            "visit_type": slot["visit_type"],
            "start_us": slot["start_us"],
            "service": request["service"],
            "plan_id": request["plan_id"]
            or ctx.state.meta[COVERAGE].get(request["patient_id"], ""),
            "status": "scheduled",
            "offer_id": offer_id,
            "booked_us": responded_us,
        }
        # Close the request (and any waitlist entry).
        ctx.state.meta[REQUESTS].pop(request["request_id"], None)
        waitlist = ctx.state.meta[WAITLIST].pop(request["request_id"], None)
        del waitlist

    # ------------------------------------------------------------------
    # Warm panel follow-ups (D-2)

    def warm_start_panel(self, ctx: Any) -> None:
        """Existing panel at cut-over: patients, plans, follow-up requests."""
        size = self.params["demand"]["initial_panel_size"]
        states = self.params["states"]
        plans = [p["plan_id"] for p in self.params["plans_rows"]]
        for i in range(size):
            gen = ctx.keyed("bt.panel", i)
            state_code = str(gen.choice(states))
            plan_id = str(gen.choice(plans))
            patient = self.population.new_patient(ctx, state_code, plan_id)
            # Panel patients predate the window (created before go-live).
            patient["source_created_at"] = _dt(ctx.now_us - int(gen.integers(30, 400) * 86400 * US))
            ctx.emit("patient", patient)
            provider_pool = list(ctx.state.meta["providers"].keys())
            provider_id = provider_pool[int(gen.integers(len(provider_pool)))]
            ctx.state.meta.setdefault("panel", {})[patient["patient_id"]] = {
                "provider_id": provider_id,
                "next_visit_day": (ctx.day + timedelta(days=int(gen.integers(0, 28)))).isoformat(),
                "service": "medication_management",
            }
            row = ctx.state.meta["panel"][patient["patient_id"]]
            ctx.state.meta[FOLLOWUPS].append(
                {
                    "patient_id": patient["patient_id"],
                    "provider_id": provider_id,
                    "service": row["service"],
                    "day": row["next_visit_day"],
                }
            )

    def _open_due_followups(self, ctx: Any) -> None:
        today_iso = ctx.day.isoformat()
        due = [f for f in ctx.state.meta[FOLLOWUPS] if f["day"] <= today_iso]
        if not due:
            return
        ctx.state.meta[FOLLOWUPS] = [f for f in ctx.state.meta[FOLLOWUPS] if f["day"] > today_iso]
        for followup in due:
            patient = ctx.state.meta[PATIENTS].get(followup["patient_id"])
            if patient is None:
                continue
            self._open_scheduling_request(
                ctx,
                patient_id=followup["patient_id"],
                state=patient["state"],
                plan_id=patient["plan_id"],
                service=followup["service"],
                request_type="follow_up",
                intake_id=None,
                continuity_provider=followup["provider_id"],
                earliest=ctx.day,
            )

    # ------------------------------------------------------------------
    # Reminders and day-of outcomes

    def _send_reminders(self, ctx: Any) -> None:
        for appointment in list(ctx.state.meta[APPOINTMENTS].values()):
            if appointment["status"] != "scheduled":
                continue
            start = _dt(appointment["start_us"])
            delta_hours = (start - ctx.now).total_seconds() / 3600
            for window, kind in ((48, "reminder_48h"), (2, "reminder_2h")):
                if 0 <= delta_hours - window < 24:
                    gen = ctx.keyed("bt.reminder", appointment["appointment_id"], kind)
                    delivered = gen.random() > self.params["outreach"]["failure_rate"]
                    ctx.emit(
                        "outreach_event",
                        {
                            "outreach_event_id": _alloc(ctx, "outreach_event").next_id(),
                            "kind": kind,
                            "patient_id": appointment["patient_id"],
                            "appointment_id": appointment["appointment_id"],
                            "request_id": None,
                            "delivered_at": ctx.now if delivered else None,
                            "responded_at": ctx.now,
                            "occurred_at": ctx.now,
                            "recorded_at": ctx.now,
                        },
                    )

    def resolve_day_appointments(self, ctx: Any) -> None:
        """Day-end: resolve today's scheduled appointments (M4-5/M4-6)."""
        day_start_us = ctx.day_start_us
        day_end_us = ctx.day_end_us
        for appointment in list(ctx.state.meta[APPOINTMENTS].values()):
            if appointment["status"] != "scheduled":
                continue
            if not (day_start_us <= appointment["start_us"] < day_end_us):
                continue
            gen = ctx.keyed("bt.outcome", appointment["appointment_id"])
            patient = ctx.state.meta[PATIENTS].get(appointment["patient_id"], {})
            no_show_p = patient.get("no_show_propensity", 0.1) * 1.0
            cancel_p = self.params["attendance"]["cancel_rate"]
            roll = gen.random()
            if roll < no_show_p:
                self._finish_appointment(ctx, appointment, "no_show", gen)
            elif roll < no_show_p + cancel_p:
                self._finish_appointment(ctx, appointment, "cancelled_patient", gen)
            else:
                self._complete_visit(ctx, appointment, gen)

    def _finish_appointment(
        self, ctx: Any, appointment: dict[str, Any], status: str, gen: Any
    ) -> None:
        appointment["status"] = status
        now_us = appointment["start_us"]
        ctx.emit(
            "appointment_event",
            {
                "appointment_event_id": _alloc(ctx, "appointment_event").next_id(),
                "appointment_id": appointment["appointment_id"],
                "event_type": status,
                "occurred_at": _dt(now_us),
                "recorded_at": _dt(now_us),
            },
        )
        ctx.emit(
            "appointment",
            {
                "appointment_id": appointment["appointment_id"],
                "request_id": appointment["request_id"],
                "offer_id": None,
                "patient_id": appointment["patient_id"],
                "provider_id": appointment["provider_id"],
                "slot_id": appointment["slot_id"],
                "visit_type": appointment["visit_type"],
                "modality": "video",
                "scheduled_start": _dt(appointment["start_us"]),
                "scheduled_end": _dt(appointment["start_us"] + 30 * 60 * US),
                "patient_timezone": "America/New_York",
                "provider_timezone": "America/New_York",
                "status": status,
                "reschedule_count": 0,
                "reschedule_of_appointment_id": None,
                "source_created_at": _dt(appointment["start_us"]),
                "source_updated_at": _dt(now_us),
            },
        )
        release_slot(ctx, appointment["slot_id"])
        if status.startswith("cancelled"):
            unbook_week(ctx, appointment["provider_id"], appointment["start_us"])
        if status == "no_show" and gen.random() < self.params["attendance"]["reengage_rate"]:
            # Re-engagement outreach (§6.T.2 rule 4).
            ctx.emit(
                "outreach_event",
                {
                    "outreach_event_id": _alloc(ctx, "outreach_event").next_id(),
                    "kind": "re_engagement",
                    "patient_id": appointment["patient_id"],
                    "appointment_id": appointment["appointment_id"],
                    "request_id": None,
                    "delivered_at": ctx.now,
                    "responded_at": None,
                    "occurred_at": ctx.now,
                    "recorded_at": ctx.now,
                },
            )
        del ctx.state.meta[APPOINTMENTS][appointment["appointment_id"]]

    def _complete_visit(self, ctx: Any, appointment: dict[str, Any], gen: Any) -> None:
        appointment["status"] = "completed"
        now_us = appointment["start_us"] + 30 * 60 * US
        ctx.emit(
            "appointment_event",
            {
                "appointment_event_id": _alloc(ctx, "appointment_event").next_id(),
                "appointment_id": appointment["appointment_id"],
                "event_type": "completed",
                "occurred_at": _dt(now_us),
                "recorded_at": _dt(now_us),
            },
        )
        ctx.emit(
            "appointment",
            {
                "appointment_id": appointment["appointment_id"],
                "request_id": appointment["request_id"],
                "offer_id": None,
                "patient_id": appointment["patient_id"],
                "provider_id": appointment["provider_id"],
                "slot_id": appointment["slot_id"],
                "visit_type": appointment["visit_type"],
                "modality": "video",
                "scheduled_start": _dt(appointment["start_us"]),
                "scheduled_end": _dt(now_us),
                "patient_timezone": "America/New_York",
                "provider_timezone": "America/New_York",
                "status": "completed",
                "reschedule_count": 0,
                "reschedule_of_appointment_id": None,
                "source_created_at": _dt(appointment["start_us"]),
                "source_updated_at": _dt(now_us),
            },
        )
        # Encounter + clinical rows (M4-6).
        encounter_id = _alloc(ctx, "encounter").next_id()
        ctx.emit(
            "encounter",
            {
                "encounter_id": encounter_id,
                "appointment_id": appointment["appointment_id"],
                "patient_id": appointment["patient_id"],
                "provider_id": appointment["provider_id"],
                "service": appointment["service"],
                "occurred_at": _dt(appointment["start_us"]),
                "source_created_at": _dt(now_us),
                "source_updated_at": _dt(now_us),
            },
        )
        ctx.emit(
            "diagnosis",
            {
                "diagnosis_id": _alloc(ctx, "diagnosis").next_id(),
                "encounter_id": encounter_id,
                "code": "F41.1",
                "description": "Generalized anxiety disorder",
                "principal": True,
                "occurred_at": _dt(now_us),
                "recorded_at": _dt(now_us),
            },
        )
        score = int(gen.integers(0, 24))
        ctx.emit(
            "assessment",
            {
                "assessment_id": _alloc(ctx, "assessment").next_id(),
                "encounter_id": encounter_id,
                "patient_id": appointment["patient_id"],
                "instrument": "PHQ9",
                "score": score,
                "occurred_at": _dt(now_us),
                "recorded_at": _dt(now_us),
            },
        )
        if appointment["service"] == "medication_management" and gen.random() < 0.6:
            ctx.emit(
                "medication_order",
                {
                    "medication_order_id": _alloc(ctx, "medication_order").next_id(),
                    "encounter_id": encounter_id,
                    "medication_class": str(
                        gen.choice(
                            ["ssri", "snri", "bupropion", "stimulant"], p=[0.5, 0.2, 0.15, 0.15]
                        )
                    ),
                    "occurred_at": _dt(now_us),
                    "recorded_at": _dt(now_us),
                },
            )
        # Follow-up recommendation drives the next request (M4-6).
        interval_weeks = 4 if appointment["service"] == "medication_management" else 2
        ctx.emit(
            "follow_up_recommendation",
            {
                "follow_up_recommendation_id": _alloc(ctx, "follow_up_recommendation").next_id(),
                "encounter_id": encounter_id,
                "treatment_plan_id": None,
                "interval_weeks": interval_weeks,
                "recommended_at": _dt(now_us),
                "recorded_at": _dt(now_us),
            },
        )
        next_day = ctx.day + timedelta(weeks=interval_weeks)
        # Continuity: follow-ups prefer the same provider (§6.T.4 band).
        ctx.state.meta[FOLLOWUPS].append(
            {
                "patient_id": appointment["patient_id"],
                "provider_id": appointment["provider_id"],
                "service": appointment["service"],
                "day": next_day.isoformat(),
            }
        )
        # Claim opens (M4-7).
        self._open_claim(ctx, appointment, encounter_id)
        del ctx.state.meta[APPOINTMENTS][appointment["appointment_id"]]

    # ------------------------------------------------------------------
    # Claims (M4-7)

    def _open_claim(self, ctx: Any, appointment: dict[str, Any], encounter_id: str) -> None:
        claim_id = _alloc(ctx, "claim").next_id()
        gen = ctx.keyed("bt.claim", claim_id)
        service = appointment["service"]
        plan_id = appointment.get("plan_id") or ""
        fee = self.params["fees"].get(service, 200.0)
        # Stable per-plan multiplier: SHA-256 entropy, NOT the salted
        # builtin (which varies per process via PYTHONHASHSEED and would
        # break cross-process determinism; the rebuild harness caught it).
        plan_fee_mult = (
            1.0
            + (int.from_bytes(hashlib.sha256(str(plan_id).encode()).digest()[:8], "big") % 5) * 0.02
        )
        total_charge = round(fee * plan_fee_mult, 2)
        # Submission lag is clamped inside the day window (§9.4): a charge
        # lag crossing the day boundary is capped, never pre-dated past the
        # batch cutoff.
        now_us = ctx.now_us + int(gen.integers(1, 72)) * 3600 * US
        if now_us > ctx.day_end_us:
            now_us = ctx.day_end_us - 60 * US
        ctx.state.meta[CLAIMS][claim_id] = {
            "claim_id": claim_id,
            "encounter_id": encounter_id,
            "patient_id": appointment["patient_id"],
            "provider_id": appointment["provider_id"],
            "plan_id": plan_id,
            "service": service,
            "total_charge": total_charge,
            "status": "submitted",
            "submitted_us": now_us,
            "stage": "adjudicate",
            "next_us": now_us + int(gen.integers(5, 30)) * 86400 * US,
        }
        denial_rate = self.params["claims"]["denial_rate_by_plan"].get(plan_id, 0.08)
        if not plan_id:
            denial_rate = 0.08
        denied = gen.random() < denial_rate
        ctx.state.meta[CLAIMS][claim_id]["denied"] = denied
        ctx.emit(
            "claim_event",
            {
                "claim_event_id": _alloc(ctx, "claim_event").next_id(),
                "claim_id": claim_id,
                "event_type": "submitted",
                "amount": total_charge,
                "amount_cents": to_cents(total_charge),
                "reason_code": None,
                "occurred_at": _dt(now_us),
                "recorded_at": _dt(now_us),
            },
        )

    def _process_claim_lifecycle(self, ctx: Any) -> None:
        """Walk open claims through their stages as each stage's time arrives.

        A claim event is only emitted when its instant falls within the
        current day window (§9.4): future stages stay in state with a
        ``next_us`` due time instead of being pre-dated into today's batch.
        """
        for claim in list(ctx.state.meta[CLAIMS].values()):
            while True:
                next_us = claim.get("next_us")
                if next_us is None or next_us > ctx.day_end_us:
                    break
                gen = ctx.keyed("bt.adjudicate", claim["claim_id"], claim["stage"])
                stage = claim["stage"]
                if stage == "adjudicate":
                    status = "denied" if claim["denied"] else "paid"
                    claim["status"] = status
                    ctx.emit(
                        "claim_event",
                        {
                            "claim_event_id": _alloc(ctx, "claim_event").next_id(),
                            "claim_id": claim["claim_id"],
                            "event_type": status,
                            "amount": (
                                0.0 if claim["denied"] else round(claim["total_charge"] * 0.8, 2)
                            ),
                            "amount_cents": (
                                0
                                if claim["denied"]
                                else to_cents(round(claim["total_charge"] * 0.8, 2))
                            ),
                            "reason_code": "CO-197" if claim["denied"] else None,
                            "occurred_at": _dt(next_us),
                            "recorded_at": _dt(next_us),
                        },
                    )
                    if not claim["denied"]:
                        self._queue_remit(ctx, claim)
                        del ctx.state.meta[CLAIMS][claim["claim_id"]]
                        break
                    # Denial: correction attempt or write-off, days later.
                    if gen.random() < 0.6:
                        claim["stage"] = "corrected"
                        claim["next_us"] = next_us + int(gen.integers(3, 10)) * 86400 * US
                    else:
                        claim["stage"] = "write_off"
                        claim["next_us"] = next_us + int(gen.integers(60, 120)) * 86400 * US
                elif stage == "corrected":
                    ctx.emit(
                        "claim_event",
                        {
                            "claim_event_id": _alloc(ctx, "claim_event").next_id(),
                            "claim_id": claim["claim_id"],
                            "event_type": "corrected",
                            "amount": None,
                            "amount_cents": None,
                            "reason_code": None,
                            "occurred_at": _dt(next_us),
                            "recorded_at": _dt(next_us),
                        },
                    )
                    claim["stage"] = "resubmitted_pay"
                    claim["next_us"] = next_us + int(gen.integers(3, 15)) * 86400 * US
                elif stage == "resubmitted_pay":
                    claim["status"] = "paid"
                    ctx.emit(
                        "claim_event",
                        {
                            "claim_event_id": _alloc(ctx, "claim_event").next_id(),
                            "claim_id": claim["claim_id"],
                            "event_type": "paid",
                            "amount": round(claim["total_charge"] * 0.8, 2),
                            "amount_cents": to_cents(round(claim["total_charge"] * 0.8, 2)),
                            "reason_code": None,
                            "occurred_at": _dt(next_us),
                            "recorded_at": _dt(next_us),
                        },
                    )
                    self._queue_remit(ctx, claim)
                    del ctx.state.meta[CLAIMS][claim["claim_id"]]
                    break
                elif stage == "write_off":
                    ctx.emit(
                        "write_off",
                        {
                            "write_off_id": _alloc(ctx, "write_off").next_id(),
                            "claim_id": claim["claim_id"],
                            "kind": "timely_filing",
                            "amount": claim["total_charge"],
                            "amount_cents": to_cents(claim["total_charge"]),
                            "written_off_at": _dt(next_us),
                            "recorded_at": _dt(next_us),
                        },
                    )
                    del ctx.state.meta[CLAIMS][claim["claim_id"]]
                    break
                else:
                    break

    def _queue_remit(self, ctx: Any, claim: dict[str, Any]) -> None:
        paid = round(claim["total_charge"] * 0.8, 2)
        adjustment = round(claim["total_charge"] - paid, 2)
        # Cents: adjustment = charge - paid is derived from component cents so
        # charge = paid + adjustment holds exactly.
        paid_cents = to_cents(paid) or 0
        ctx.state.meta[REMIT_DUE].setdefault(claim["plan_id"], []).append(
            {
                "claim_id": claim["claim_id"],
                "paid": paid,
                "adjustment": adjustment,
                "patient_resp": 0.0,
                "paid_cents": paid_cents,
                "adjustment_cents": (to_cents(claim["total_charge"]) or 0) - paid_cents,
                "patient_resp_cents": 0,
            }
        )

    def _expire_stale_requests(self, ctx: Any) -> None:
        """Requests older than the timeout close out (waitlist exit)."""
        timeout_days = self.params["scheduling"]["request_timeout_days"]
        cutoff_us = ctx.now_us - timeout_days * 86400 * US
        for request_id in list(ctx.state.meta[REQUESTS].keys()):
            request = ctx.state.meta[REQUESTS][request_id]
            if request["opened_us"] < cutoff_us:
                del ctx.state.meta[REQUESTS][request_id]
                waitlist = ctx.state.meta[WAITLIST].pop(request_id, None)
                if waitlist is not None:
                    ctx.emit(
                        "waitlist_entry",
                        {
                            "waitlist_entry_id": waitlist["waitlist_entry_id"],
                            "request_id": request_id,
                            "patient_id": request["patient_id"],
                            "entered_at": _dt(request["opened_us"]),
                            "desired_earliest": date.fromisoformat(request["earliest"]),
                            "desired_latest": None,
                            "exit_at": ctx.now,
                            "exit_reason": "timeout",
                            "source_created_at": _dt(request["opened_us"]),
                            "source_updated_at": ctx.now,
                        },
                    )

    # ------------------------------------------------------------------
    # Day end: remits weekly per payer

    def on_day_end(self, ctx: Any) -> None:
        self.resolve_day_appointments(ctx)
        if ctx.day.weekday() == 4:  # Friday: weekly remits (M4-7)
            self._emit_remits(ctx)

    def _emit_remits(self, ctx: Any) -> None:
        payer_of_plan = {p["plan_id"]: p["payer_id"] for p in self.params["plans_rows"]}
        for plan_id, lines in list(ctx.state.meta[REMIT_DUE].items()):
            if not lines:
                continue
            # Checkpoints written before the cents columns existed hold queued
            # lines without *_cents keys; derive them so those runs can resume.
            for line in lines:
                line.setdefault("paid_cents", to_cents(line["paid"]) or 0)
                line.setdefault("adjustment_cents", to_cents(line["adjustment"]) or 0)
                line.setdefault("patient_resp_cents", to_cents(line["patient_resp"]) or 0)
            payer_id = payer_of_plan.get(plan_id, "TPAY_00000001")
            remittance_id = _alloc(ctx, "remittance").next_id()
            total = round(sum(line["paid"] for line in lines), 2)
            # Cents total is the exact sum of the line cents (may differ from
            # to_cents(total) by a cent when float line sums drift).
            total_cents = sum(line["paid_cents"] for line in lines)
            now_us = ctx.at_local(16, 0)
            ctx.emit(
                "remittance",
                {
                    "remittance_id": remittance_id,
                    "payer_id": payer_id,
                    "method": "eft",
                    "total_amount": total,
                    "total_amount_cents": total_cents,
                    "paid_at": _dt(now_us),
                    "recorded_at": _dt(now_us),
                },
            )
            for line in lines:
                ctx.emit(
                    "remittance_line",
                    {
                        "remittance_line_id": _alloc(ctx, "remittance_line").next_id(),
                        "remittance_id": remittance_id,
                        "claim_id": line["claim_id"],
                        "paid_amount": line["paid"],
                        "paid_amount_cents": line["paid_cents"],
                        "adjustment_group": "CO",
                        "reason_code": "CO-45",
                        "adjustment_amount": line["adjustment"],
                        "adjustment_amount_cents": line["adjustment_cents"],
                        "patient_responsibility": line["patient_resp"],
                        "patient_responsibility_cents": line["patient_resp_cents"],
                        "recorded_at": _dt(now_us),
                    },
                )
            ctx.state.meta[REMIT_DUE][plan_id] = []
