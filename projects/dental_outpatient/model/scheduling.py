"""Patients, appointment requests, bookings, the appointment lifecycle and recalls (M3).

Demand -> booking -> outcome, as a practice-management system would record it:

1. **Requests** arrive during the day: recall requests from patients due back,
   new-patient requests and urgent requests per location. Every request is
   recorded, including the ones that find no acceptable slot (unmet demand).
2. **Booking** puts the appointment in the earliest gap on the start-time grid
   inside a published clinical interval of a provider with the right role
   (``WorkforceFlows.bookable_intervals``); a provider is never double booked.
3. **Lifecycle** uses the source status codes (SCH, CNF, ARR, CMP, BRK, CXP, CXO,
   RSC) through the appointment lifecycle machine. Patient cancellations may
   rebook (RSC, linked to the replacement); provider absences cancel or rebook
   the provider's appointments (CXO / RSC with reason provider_unavailable).
4. **Recalls**: a completed hygiene or new-patient visit creates a six-month
   recall. Compliant patients ask to book near the due date; others lapse.

Hidden patient traits (no-show propensity, recall compliance) are latent truth
(``latent/patient_trait``) and never depend on demographics.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import numpy as np

from common.engine.clock import US, to_us
from common.engine.engine import Ctx
from common.utilities.ids import IdAllocator

from ..catalog import ID_PREFIXES
from ..config.models import DentalEngineConfig, Facility
from .org import OrgFlows, payer_id
from .scenarios import (
    cancel_rate_for,
    confirm_rate_for,
    no_show_multiplier,
    reschedule_share_for,
)
from .workforce import WorkforceFlows

SCHED = "sched"
ACTIVE = ("SCH", "CNF")
HOUR_CONFIRM = 10
HOUR_PATIENT_CANCEL = 12
REMINDER_RECORDED_MINUTES = 0


def _dt(us: int) -> datetime:
    return datetime.fromtimestamp(us / US, tz=UTC)


def _next_version(row: dict[str, Any], at: datetime) -> datetime:
    """A source_updated_at strictly after the row's previous version.

    Two changes can share an instant (a rebook cancelled again by a second
    sick call at the same 06:15); a 1 µs bump keeps every version distinct.
    """
    at_us = max(to_us(at), row.get("upd_us", -1) + 1)
    row["upd_us"] = at_us
    return _dt(at_us)


def _weighted(gen: np.random.Generator, weights: dict[str, float]) -> str:
    keys = list(weights)
    p = np.array([weights[k] for k in keys], dtype=float)
    return str(keys[int(gen.choice(len(keys), p=p / p.sum()))])


class SchedulingFlows:
    """Emits patients, requests, appointments, status events and recalls."""

    def __init__(self, cfg: DentalEngineConfig, org: OrgFlows, wf: WorkforceFlows) -> None:
        self.cfg = cfg
        self.org = org
        self.wf = wf
        self.sc = cfg.scheduling
        self.att = cfg.attendance
        a, b = cfg.patients.no_show_propensity_beta
        self.mean_propensity = a / (a + b)
        self.payer_ids = [payer_id(i) for i in range(len(cfg.payers))]
        self.key_of = {fid: key for key, fid in org.facility_ids.items()}
        #: Called as listener(ctx, appointment_id, appt_dict, arrived_at, completed_at)
        #: right after an appointment transitions to CMP.
        self.complete_listeners: list[
            Callable[[Ctx, str, dict[str, Any], datetime, datetime], None]
        ] = []
        #: Called as listener(ctx, appointment_id, appt_dict, status_code, at, new_aid)
        #: when an appointment enters CXP, CXO, BRK or RSC.
        self.outcome_listeners: list[
            Callable[[Ctx, str, dict[str, Any], str, datetime, str | None], None]
        ] = []
        wf.cancel_listeners.append(self.on_provider_unavailable)

    # -- state ---------------------------------------------------------------

    @staticmethod
    def meta(ctx: Ctx) -> dict[str, Any]:
        meta: dict[str, Any] = ctx.state.meta.setdefault(SCHED, {})
        for key in (
            "patients",
            "by_facility",
            "appts",
            "booked",
            "recalls",
            "recall_request_on",
            "recall_lapse_on",
        ):
            meta.setdefault(key, {})
        return meta

    def _alloc(self, ctx: Ctx, entity: str) -> str:
        return IdAllocator(ctx.state.counters, entity, ID_PREFIXES[entity]).next_id()

    def _local_us(self, ctx: Ctx, day: date, minute_of_day: int) -> int:
        return to_us(ctx.local_dt(day, time(minute_of_day // 60, minute_of_day % 60)))

    # -- patients ------------------------------------------------------------

    def _new_patient(self, ctx: Ctx, fac: Facility, registered: datetime) -> str:
        meta = self.meta(ctx)
        pid = self._alloc(ctx, "patient")
        gen = ctx.keyed("do.patient", pid)
        demo = self.cfg.demographics
        sex = _weighted(gen, demo.sex)
        groups = {g.label: g.weight for g in demo.age_groups}
        label = _weighted(gen, groups)  # draw once, then look the group up
        group = next(g for g in demo.age_groups if g.label == label)
        age = int(gen.integers(group.min, group.max + 1))
        birth = registered.date() - timedelta(days=365 * age + int(gen.integers(0, 365)))
        firsts = self.wf.people._first_female if sex == "F" else self.wf.people._first_male
        weights = self.cfg.patients.payer_weights
        payer = self.payer_ids[int(gen.choice(len(weights), p=np.array(weights) / sum(weights)))]
        a, b = self.cfg.patients.no_show_propensity_beta
        ca, cb = self.cfg.patients.recall_compliance_beta
        propensity = round(float(gen.beta(a, b)), 4)
        compliance = round(float(gen.beta(ca, cb)), 4)
        fid = self.org.facility_ids[fac.key]
        meta["patients"][pid] = [fid, payer, propensity, compliance, birth.isoformat()]
        meta["by_facility"].setdefault(fid, []).append(pid)
        ctx.emit(
            "patient",
            {
                "patient_id": pid,
                "first_name": str(firsts[int(gen.integers(len(firsts)))]),
                "last_name": str(
                    self.wf.people._last[int(gen.integers(len(self.wf.people._last)))]
                ),
                "sex": sex,
                "birth_date": birth,
                "home_facility_id": fid,
                "payer_id": payer,
                "_op": "I",
                "source_created_at": registered,
                "source_updated_at": registered,
            },
        )
        ctx.emit(
            "latent/patient_trait",
            {"patient_id": pid, "no_show_propensity": propensity, "recall_compliance": compliance},
        )
        return pid

    # -- day 0 ---------------------------------------------------------------

    def init(self, ctx: Ctx) -> None:
        """The active patient panel of every location open on day 0."""
        day0 = ctx.day
        pat = self.cfg.patients
        for fac in self.cfg.organization.facilities:
            if fac.opening_date > day0:
                continue
            for n in range(fac.operatories * pat.panel_per_operatory):
                gen = ctx.keyed("do.panel", fac.key, n)
                last_visit = day0 - timedelta(
                    days=int(gen.integers(1, pat.last_visit_days_max + 1))
                )
                years = int(gen.integers(0, pat.registered_years_max + 1))
                registered_day = max(fac.opening_date, last_visit - timedelta(days=365 * years))
                registered = ctx.local_dt(min(registered_day, last_visit), time(9, 0))
                pid = self._new_patient(ctx, fac, registered)
                self._create_recall(
                    ctx,
                    pid,
                    origin=None,
                    due=last_visit + timedelta(days=self.cfg.recall.interval_days),
                    created=ctx.local_dt(last_visit, time(17, 0)),
                )

    # -- recalls -------------------------------------------------------------

    def _create_recall(
        self, ctx: Ctx, pid: str, origin: str | None, due: date, created: datetime
    ) -> None:
        meta = self.meta(ctx)
        rid = self._alloc(ctx, "recall")
        ctx.track("recall", rid)
        rec = {
            "patient": pid,
            "origin": origin,
            "due": due.isoformat(),
            "status": "pending",
            "appt": None,
            "created_us": to_us(created),
            "retried": False,
        }
        meta["recalls"][rid] = rec
        self._emit_recall(ctx, rid, created, op="I")
        self._plan_recall(ctx, rid, created.date())

    def _plan_recall(self, ctx: Ctx, rid: str, today: date) -> None:
        """Compliant patients ask to book near the due date; others lapse."""
        meta = self.meta(ctx)
        rec = meta["recalls"][rid]
        due = date.fromisoformat(rec["due"])
        compliance = meta["patients"][rec["patient"]][3]
        gen = ctx.keyed("do.recall.plan", rid, today.toordinal())
        lo, hi = self.cfg.recall.request_lead_days
        if gen.random() < compliance:
            request_on = max(
                today + timedelta(days=1), due - timedelta(days=int(gen.integers(lo, hi + 1)))
            )
            meta["recall_request_on"].setdefault(request_on.isoformat(), []).append(rid)
        lapse_on = max(
            today + timedelta(days=1), due + timedelta(days=self.cfg.recall.lapse_after_days)
        )
        meta["recall_lapse_on"].setdefault(lapse_on.isoformat(), []).append(rid)

    def _emit_recall(self, ctx: Ctx, rid: str, at: datetime, op: str) -> None:
        rec = self.meta(ctx)["recalls"][rid]
        at = _next_version(rec, at)
        ctx.emit(
            "recall",
            {
                "recall_id": rid,
                "patient_id": rec["patient"],
                "origin_appointment_id": rec["origin"],
                "due_date": date.fromisoformat(rec["due"]),
                "status": rec["status"],
                "scheduled_appointment_id": rec["appt"],
                "_op": op,
                "source_created_at": _dt(rec["created_us"]),
                "source_updated_at": at,
            },
        )

    def _set_recall(
        self, ctx: Ctx, rid: str, status: str, at: datetime, appt: str | None = None
    ) -> None:
        meta = self.meta(ctx)
        rec = meta["recalls"][rid]
        ctx.transition("recall", rid, status)
        rec["status"] = status
        rec["appt"] = appt
        self._emit_recall(ctx, rid, at, op="U")
        if status in ("completed", "lapsed"):
            del meta["recalls"][rid]
            ctx.state.meta.get(ctx.LIFECYCLE_KEY, {}).get("recall", {}).pop(rid, None)

    def _recall_back_to_pending(self, ctx: Ctx, rid: str | None, at: datetime) -> None:
        if rid is None or rid not in self.meta(ctx)["recalls"]:
            return
        self._set_recall(ctx, rid, "pending", at)
        retry = ctx.day + timedelta(days=self.cfg.recall.retry_days)
        self.meta(ctx)["recall_request_on"].setdefault(retry.isoformat(), []).append(rid)

    # -- booking -------------------------------------------------------------

    def find_slot(
        self,
        ctx: Ctx,
        facility_id: str,
        role: str,
        first_day: date,
        last_day: date,
        minutes: int,
        not_before_us: int | None,
    ) -> tuple[str, int] | None:
        """Earliest (provider, start_us) gap on the grid, least-loaded provider on ties."""
        meta = self.meta(ctx)
        grid = self.sc.grid_minutes * 60 * US
        length = minutes * 60 * US
        day = first_day
        while day <= last_day:
            best: tuple[int, int, str] | None = None
            for pid, start, end in self.wf.bookable_intervals(ctx, facility_id, day, role):
                booked = sorted(meta["booked"].get(f"{pid}|{day.isoformat()}", []))
                floor = start if not_before_us is None else max(start, not_before_us)
                t = start + -(-(floor - start) // grid) * grid
                for b_start, b_end, _aid in booked:
                    if b_end <= t:
                        continue
                    if t + length <= b_start:
                        break
                    t = start + -(-(b_end - start) // grid) * grid
                if t + length <= end:
                    load = sum(b[1] - b[0] for b in booked)
                    cand = (t, load, pid)
                    if best is None or cand < best:
                        best = cand
            if best is not None:
                return best[2], best[0]
            day += timedelta(days=1)
        return None

    def _book(
        self,
        ctx: Ctx,
        *,
        patient: str,
        facility_id: str,
        atype: str,
        provider: str,
        start_us: int,
        request_id: str,
        recall_id: str | None,
        at: datetime,
        duration_minutes: int | None = None,
    ) -> str:
        meta = self.meta(ctx)
        aid = self._alloc(ctx, "appointment")
        minutes = (
            duration_minutes if duration_minutes is not None else self.sc.appointment_minutes[atype]
        )
        end_us = start_us + minutes * 60 * US
        start_day = _dt(start_us).astimezone(ctx.home_tz).date()
        lead = (start_day - at.astimezone(ctx.home_tz).date()).days
        gen = ctx.keyed("do.appt.plan", aid)
        confirm_on = None
        # Strictly later than the confirmation day: today's pass has already run.
        if lead > self.att.confirm_days_before:
            confirm_on = (start_day - timedelta(days=self.att.confirm_days_before)).isoformat()
        cancel_on = None
        cancel_rate = cancel_rate_for(ctx, self.org, facility_id, self.att.cancel_rate, start_day)
        if lead >= 2 and gen.random() < cancel_rate:
            offset = int(gen.integers(1, lead))
            cancel_on = (at.astimezone(ctx.home_tz).date() + timedelta(days=offset)).isoformat()
        appt = {
            "patient": patient,
            "fid": facility_id,
            "provider": provider,
            "type": atype,
            "minutes": minutes,
            "start_us": start_us,
            "end_us": end_us,
            "date": start_day.isoformat(),
            "status": "SCH",
            "request": request_id,
            "recall": recall_id,
            "lead": lead,
            "confirmed": False,
            "confirm_on": confirm_on,
            "cancel_on": cancel_on,
            "reason": None,
            "resched_to": None,
            "created_us": to_us(at),
        }
        meta["appts"][aid] = appt
        meta["booked"].setdefault(f"{provider}|{start_day.isoformat()}", []).append(
            [start_us, end_us, aid]
        )
        ctx.track("appointment", aid)
        self._emit_appointment(ctx, aid, at, op="I")
        self._emit_event(ctx, aid, "SCH", at, None)
        rec = meta["recalls"].get(recall_id) if recall_id is not None else None
        if rec is not None and recall_id is not None:
            if rec["status"] == "pending":
                self._set_recall(ctx, recall_id, "scheduled", at, appt=aid)
            else:  # already scheduled: a rebook moves it to the replacement
                rec["appt"] = aid
                self._emit_recall(ctx, recall_id, at, op="U")
        return aid

    def _emit_appointment(self, ctx: Ctx, aid: str, at: datetime, op: str) -> None:
        a = self.meta(ctx)["appts"][aid]
        at = _next_version(a, at)
        ctx.emit(
            "appointment",
            {
                "appointment_id": aid,
                "appointment_request_id": a["request"],
                "patient_id": a["patient"],
                "facility_id": a["fid"],
                "provider_id": a["provider"],
                "appointment_type": a["type"],
                "scheduled_start_at": _dt(a["start_us"]),
                "scheduled_end_at": _dt(a["end_us"]),
                "status_code": a["status"],
                "cancel_reason": a["reason"],
                "rescheduled_to_appointment_id": a["resched_to"],
                "recall_id": a["recall"],
                "_op": op,
                "source_created_at": _dt(a["created_us"]),
                "source_updated_at": at,
            },
        )

    def _emit_event(self, ctx: Ctx, aid: str, code: str, at: datetime, reason: str | None) -> None:
        ctx.emit(
            "appointment_event",
            {
                "appointment_event_id": self._alloc(ctx, "appointment_event"),
                "appointment_id": aid,
                "status_code": code,
                "reason": reason,
                "occurred_at": at,
                "recorded_at": at,
            },
        )

    def _set_status(
        self,
        ctx: Ctx,
        aid: str,
        code: str,
        at: datetime,
        reason: str | None = None,
        resched_to: str | None = None,
    ) -> None:
        meta = self.meta(ctx)
        a = meta["appts"][aid]
        ctx.transition("appointment", aid, code)
        a["status"] = code
        a["reason"] = reason
        a["resched_to"] = resched_to
        if code == "CNF":
            a["confirmed"] = True
        if code in ("CXP", "CXO", "RSC"):
            key = f"{a['provider']}|{a['date']}"
            meta["booked"][key] = [b for b in meta["booked"].get(key, []) if b[2] != aid]
        self._emit_appointment(ctx, aid, at, op="U")
        self._emit_event(ctx, aid, code, at, reason)
        if code in ("CXP", "CXO", "BRK", "RSC"):
            for listener in self.outcome_listeners:
                listener(ctx, aid, a, code, at, resched_to)

    # -- requests ------------------------------------------------------------

    def _request(
        self,
        ctx: Ctx,
        *,
        at_us: int,
        patient: str,
        fac: Facility,
        atype: str,
        channel: str,
        is_new: bool,
        recall_id: str | None,
        treatment_plan_id: str | None = None,
        duration_minutes: int | None = None,
    ) -> str | None:
        meta = self.meta(ctx)
        today = ctx.day
        at = _dt(at_us)
        fid = self.org.facility_ids[fac.key]
        req_id = self._alloc(ctx, "appointment_request")
        gen = ctx.keyed("do.request", req_id)
        earliest = today + timedelta(days=self.sc.earliest_offset_days[atype])
        horizon_end = today + timedelta(days=self.cfg.workforce.availability_horizon_days)
        not_before = at_us + self.sc.same_day_lead_minutes * 60 * US if earliest == today else None
        minutes = (
            duration_minutes if duration_minutes is not None else self.sc.appointment_minutes[atype]
        )
        slot = self.find_slot(
            ctx,
            fid,
            self.sc.appointment_role[atype],
            earliest,
            horizon_end,
            minutes,
            not_before,
        )
        lo, hi = self.sc.max_wait_days[atype]
        max_wait = int(gen.integers(lo, hi + 1))
        first_available = None
        aid = None
        if slot is not None:
            first_available = _dt(slot[1]).astimezone(ctx.home_tz).date()
            if (first_available - today).days <= max_wait:
                aid = self._book(
                    ctx,
                    patient=patient,
                    facility_id=fid,
                    atype=atype,
                    provider=slot[0],
                    start_us=slot[1],
                    request_id=req_id,
                    recall_id=recall_id,
                    at=at,
                    duration_minutes=minutes,
                )
        ctx.emit(
            "appointment_request",
            {
                "appointment_request_id": req_id,
                "patient_id": patient,
                "facility_id": fid,
                "appointment_type": atype,
                "channel": channel,
                "is_new_patient": is_new,
                "earliest_date": earliest,
                "first_available_date": first_available,
                "disposition": "booked" if aid else "no_acceptable_slot",
                "appointment_id": aid,
                "treatment_plan_id": treatment_plan_id,
                "occurred_at": at,
                "recorded_at": at,
            },
        )
        if aid is None and recall_id is not None and recall_id in meta["recalls"]:
            rec = meta["recalls"][recall_id]
            if not rec["retried"]:
                rec["retried"] = True
                retry = today + timedelta(days=self.cfg.recall.retry_days)
                meta["recall_request_on"].setdefault(retry.isoformat(), []).append(recall_id)
        return aid

    def _demand_today(self, ctx: Ctx) -> list[tuple[int, int, dict[str, Any]]]:
        """(time, order, request kwargs) for every request arriving today."""
        meta = self.meta(ctx)
        today = ctx.day
        sc = self.sc
        h0, h1 = sc.request_hours
        out: list[tuple[int, int, dict[str, Any]]] = []

        def at_random(gen: np.random.Generator) -> int:
            return self._local_us(ctx, today, int(gen.integers(h0 * 60, h1 * 60)))

        for rid in meta["recall_request_on"].pop(today.isoformat(), []):
            rec = meta["recalls"].get(rid)
            if rec is None or rec["status"] != "pending":
                continue
            fid = meta["patients"][rec["patient"]][0]
            gen = ctx.keyed("do.recall.request", rid, today.toordinal())
            out.append(
                (
                    at_random(gen),
                    len(out),
                    {
                        "patient": rec["patient"],
                        "fac": self.org.facilities[self.key_of[fid]],
                        "atype": "hygiene_recall",
                        "channel": _weighted(gen, sc.channels["hygiene_recall"]),
                        "is_new": False,
                        "recall_id": rid,
                    },
                )
            )
        scale = sc.weekday_factors[today.weekday()] * sc.monthly_factors[today.month - 1]
        for fac in self.cfg.organization.facilities:
            fid = self.org.facility_ids[fac.key]
            if ctx.lifecycle_current("facility", fid) != "open":
                continue
            gen = ctx.keyed("do.demand", fac.key, today.toordinal())
            n_new = int(gen.poisson(sc.new_patients_per_operatory_day * fac.operatories * scale))
            n_urgent = int(gen.poisson(sc.urgent_per_operatory_day * fac.operatories * scale))
            for _ in range(n_new):
                out.append(
                    (
                        at_random(gen),
                        len(out),
                        {
                            "new": True,
                            "fac": fac,
                            "atype": "new_patient",
                            "channel": _weighted(gen, sc.channels["new_patient"]),
                        },
                    )
                )
            panel = meta["by_facility"].get(fid, [])
            for _ in range(n_urgent):
                existing = bool(panel) and gen.random() < sc.urgent_existing_patient_share
                kwargs: dict[str, Any] = {
                    "fac": fac,
                    "atype": "urgent",
                    "channel": _weighted(gen, sc.channels["urgent"]),
                }
                if existing:
                    kwargs["patient"] = panel[int(gen.integers(len(panel)))]
                else:
                    kwargs["new"] = True
                out.append((at_random(gen), len(out), kwargs))
        return sorted(out, key=lambda item: (item[0], item[1]))

    # -- daily hooks ---------------------------------------------------------

    def on_day_start(self, ctx: Ctx) -> None:
        meta = self.meta(ctx)
        today = ctx.day
        iso = today.isoformat()
        for aid in sorted(meta["appts"]):
            a = meta["appts"][aid]
            if a["status"] == "SCH" and a["confirm_on"] == iso:
                gen = ctx.keyed("do.confirm", aid)
                confirm_rate = confirm_rate_for(ctx, self.org, a["fid"], self.att.confirm_rate)
                if gen.random() < confirm_rate:
                    at = ctx.local_dt(today, time(HOUR_CONFIRM, int(gen.integers(0, 60))))
                    self._set_status(ctx, aid, "CNF", at)
        for aid in sorted(meta["appts"]):
            a = meta["appts"][aid]
            if a["status"] in ACTIVE and a["cancel_on"] == iso:
                self._patient_cancel(ctx, aid)
        for rid in meta["recall_lapse_on"].pop(iso, []):
            rec = meta["recalls"].get(rid)
            if rec is not None and rec["status"] == "pending":
                self._set_recall(ctx, rid, "lapsed", ctx.local_dt(today, time(1, 0)))
        for at_us, _order, kwargs in self._demand_today(ctx):
            if kwargs.pop("new", False):
                kwargs["patient"] = self._new_patient(ctx, kwargs["fac"], _dt(at_us))
                kwargs["is_new"] = True
            kwargs.setdefault("is_new", False)
            kwargs.setdefault("recall_id", None)
            self._request(ctx, at_us=at_us, **kwargs)

    def _patient_cancel(self, ctx: Ctx, aid: str) -> None:
        a = self.meta(ctx)["appts"][aid]
        gen = ctx.keyed("do.cancel", aid)
        at = ctx.local_dt(ctx.day, time(HOUR_PATIENT_CANCEL, int(gen.integers(0, 60))))
        resched_share = reschedule_share_for(ctx, self.org, a["fid"], self.att.reschedule_share)
        if gen.random() < resched_share:
            lo, hi = self.att.reschedule_delay_days
            orig = date.fromisoformat(a["date"])
            first = max(
                ctx.day + timedelta(days=1), orig + timedelta(days=int(gen.integers(lo, hi + 1)))
            )
            last = ctx.day + timedelta(days=self.cfg.workforce.availability_horizon_days)
            if self._rebook(ctx, aid, first, last, None, at, "patient_request"):
                return
        self._set_status(ctx, aid, "CXP", at, reason="patient_request")
        self._recall_back_to_pending(ctx, a["recall"], at)

    def _rebook(
        self,
        ctx: Ctx,
        aid: str,
        first: date,
        last: date,
        not_before: int | None,
        at: datetime,
        reason: str,
    ) -> bool:
        """Book a replacement and mark the original RSC; False if no slot."""
        if first > last:
            return False
        a = self.meta(ctx)["appts"][aid]
        minutes = int(a.get("minutes") or self.sc.appointment_minutes[a["type"]])
        slot = self.find_slot(
            ctx,
            a["fid"],
            self.sc.appointment_role[a["type"]],
            first,
            last,
            minutes,
            not_before,
        )
        if slot is None:
            return False
        recall = a["recall"]
        new_aid = self._book(
            ctx,
            patient=a["patient"],
            facility_id=a["fid"],
            atype=a["type"],
            provider=slot[0],
            start_us=slot[1],
            request_id=a["request"],
            recall_id=recall,
            at=at,
            duration_minutes=minutes,
        )
        self._set_status(ctx, aid, "RSC", at, reason=reason, resched_to=new_aid)
        return True

    def on_provider_unavailable(self, ctx: Ctx, provider: str, day: date, at: datetime) -> None:
        """Published time was cancelled: rebook or cancel that provider-day's appointments."""
        meta = self.meta(ctx)
        booked = sorted(meta["booked"].get(f"{provider}|{day.isoformat()}", []))
        for _s, _e, aid in booked:
            a = meta["appts"].get(aid)
            if a is None or a["status"] not in ACTIVE:
                continue
            not_before = to_us(at) + self.sc.same_day_lead_minutes * 60 * US
            last = max(day, ctx.day) + timedelta(days=14)
            horizon = ctx.day + timedelta(days=self.cfg.workforce.availability_horizon_days)
            if self._rebook(
                ctx,
                aid,
                max(day, ctx.day),
                min(last, horizon),
                not_before,
                at,
                "provider_unavailable",
            ):
                continue
            self._set_status(ctx, aid, "CXO", at, reason="provider_unavailable")
            self._recall_back_to_pending(ctx, a["recall"], at)

    def no_show_probability(self, ctx: Ctx, aid: str) -> float:
        a = self.meta(ctx)["appts"][aid]
        propensity = self.meta(ctx)["patients"][a["patient"]][2]
        start_day = date.fromisoformat(a["date"])
        p = (
            self.att.no_show_base
            * (propensity / self.mean_propensity)
            * self.att.no_show_weekday_factors[start_day.weekday()]
            * (1.0 + self.att.no_show_lead_per_day * a["lead"])
            * (self.att.no_show_confirmed_multiplier if a["confirmed"] else 1.0)
            * self.att.facility_no_show_multiplier.get(self.key_of[a["fid"]], 1.0)
            * no_show_multiplier(ctx, self.org, a["fid"], bool(a["confirmed"]), start_day)
        )
        return float(min(p, self.att.no_show_max))

    def on_day_end(self, ctx: Ctx) -> None:
        meta = self.meta(ctx)
        today = ctx.day.isoformat()
        for aid in sorted(meta["appts"]):
            a = meta["appts"][aid]
            if a["date"] != today or a["status"] not in ACTIVE:
                continue
            gen = ctx.keyed("do.outcome", aid)
            if gen.random() < self.no_show_probability(ctx, aid):
                at = _dt(a["start_us"] + 15 * 60 * US)
                self._set_status(ctx, aid, "BRK", at)
                self._recall_back_to_pending(ctx, a["recall"], at)
                continue
            arrive = max(a["start_us"] - self.att.arrive_minutes_before * 60 * US, a["created_us"])
            arrived_dt = _dt(arrive)
            self._set_status(ctx, aid, "ARR", arrived_dt)
            done = _dt(a["end_us"])
            self._set_status(ctx, aid, "CMP", done)
            if a["recall"] is not None and a["recall"] in meta["recalls"]:
                self._set_recall(ctx, a["recall"], "completed", done, appt=aid)
            if a["type"] in ("hygiene_recall", "new_patient"):
                self._create_recall(
                    ctx,
                    a["patient"],
                    origin=aid,
                    due=ctx.day + timedelta(days=self.cfg.recall.interval_days),
                    created=done,
                )
            for listener in self.complete_listeners:
                listener(ctx, aid, a, arrived_dt, done)
        self._prune(ctx)

    def _prune(self, ctx: Ctx) -> None:
        """Forget appointments that are finished and in the past."""
        meta = self.meta(ctx)
        today = ctx.day.isoformat()
        done = [
            aid
            for aid, a in meta["appts"].items()
            if a["date"] <= today and a["status"] not in ACTIVE
        ]
        lifecycle = ctx.state.meta.get(ctx.LIFECYCLE_KEY, {}).get("appointment", {})
        for aid in done:
            del meta["appts"][aid]
            lifecycle.pop(aid, None)
        for key in [k for k in meta["booked"] if k.split("|")[1] <= today]:
            del meta["booked"][key]
