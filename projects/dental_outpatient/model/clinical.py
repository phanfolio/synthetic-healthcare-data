"""Clinical visit recording, procedures and treatment plans (M4a).

A completed appointment produces exactly one ``encounter`` and its
``procedure_performed`` charge lines, written at check-out. Exams on routine
visits may diagnose findings, which become a ``treatment_plan`` and
``treatment_plan_item`` rows. Accepted items are packed into restorative
appointments (booked with dentists); cancellations and no-shows return the
items to the accepted backlog, and a completed restorative visit posts the
fulfilling procedure lines and completes the linked items.

Rendering follows ``procedure_role_eligibility``: a procedure is attributed to
the booked provider when that role is eligible, otherwise to the least-loaded
on-duty provider of a suitable role (a dentist for diagnostic exams on
hygiene visits, a hygienist for periodontic treatment inside a restorative
visit). If no eligible provider is available the procedure is skipped and, for
a restorative item, returned to the backlog.

State lives in ``SimState.meta[CLIN]`` and is JSON-native (ADR-004): dates as
ISO strings, instants as epoch microseconds. Ids use the ``DENC_``/``DPRF_``/
``DTPL_``/``DTPI_`` prefixes (ADR-009).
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
from ..config.models import DentalEngineConfig, Procedure
from .org import OrgFlows, payer_id, procedure_id
from .scenarios import acceptance_multiplier, finding_multiplier
from .scheduling import SchedulingFlows
from .workforce import WorkforceFlows

CLIN = "clin"


def _dt(us: int) -> datetime:
    return datetime.fromtimestamp(us / US, tz=UTC)


def _next_version(row: dict[str, Any], at: datetime) -> datetime:
    """A ``source_updated_at`` strictly after the row's previous version."""
    at_us = max(to_us(at), row.get("upd_us", -1) + 1)
    row["upd_us"] = at_us
    return _dt(at_us)


def _weighted(gen: np.random.Generator, weights: dict[str, float]) -> str:
    keys = list(weights)
    p = np.array([weights[k] for k in keys], dtype=float)
    return str(keys[int(gen.choice(len(keys), p=p / p.sum()))])


class ClinicalFlows:
    """Emits encounters, performed procedures and treatment plans."""

    def __init__(
        self,
        cfg: DentalEngineConfig,
        org: OrgFlows,
        wf: WorkforceFlows,
        sched: SchedulingFlows,
    ) -> None:
        self.cfg = cfg
        self.org = org
        self.wf = wf
        self.sched = sched
        sched.complete_listeners.append(self.on_appointment_completed)
        sched.outcome_listeners.append(self.on_appointment_outcome)
        #: Called as ``listener(ctx, encounter_info, performed_lines)`` after an
        #: encounter is recorded, so FinanceFlows can post ledger lines, checkout
        #: payments and claims. ``encounter_info`` is a dict with keys
        #: ``encounter_id``, ``appointment_id``, ``patient_id``, ``facility_id``,
        #: ``provider_id``, ``checked_in_at``, ``checked_out_at``, ``recorded_at``
        #: and ``service_date``; each element of ``performed_lines`` has keys
        #: ``procedure_performed_id``, ``encounter_id``, ``procedure_id``,
        #: ``procedure_code``, ``category``, ``rendering_provider_id``,
        #: ``tooth_or_area``, ``quantity``, ``gross_charge_cents``,
        #: ``treatment_plan_item_id``, ``service_date``, ``occurred_at`` and
        #: ``recorded_at``.
        self.encounter_listeners: list[
            Callable[[Ctx, dict[str, Any], list[dict[str, Any]]], None]
        ] = []
        self.proc_by_code = {
            proc.code: (procedure_id(i), proc) for i, proc in enumerate(cfg.procedures)
        }
        self.proc_by_id = {procedure_id(i): proc for i, proc in enumerate(cfg.procedures)}
        self.payer_by_id = {payer_id(j): payer for j, payer in enumerate(cfg.payers)}
        self.finding_priority = {f.code: f.priority for f in cfg.clinical.findings}

    # -- state ---------------------------------------------------------------

    @staticmethod
    def meta(ctx: Ctx) -> dict[str, Any]:
        meta: dict[str, Any] = ctx.state.meta.setdefault(CLIN, {})
        for key in ("perio", "plans", "items", "decide_on", "request_on", "appt_items"):
            meta.setdefault(key, {})
        return meta

    def _alloc(self, ctx: Ctx, entity: str) -> str:
        return IdAllocator(ctx.state.counters, entity, ID_PREFIXES[entity]).next_id()

    # -- patient profile -----------------------------------------------------

    def _age_group(self, ctx: Ctx, pid: str, service_date: date) -> str:
        row = self.sched.meta(ctx)["patients"].get(pid)
        if row is None or len(row) < 5:
            return "adult"
        age = (service_date - date.fromisoformat(row[4])).days // 365
        for group in self.cfg.demographics.age_groups:
            if group.min <= age <= group.max:
                return group.label
        return "adult"

    def _is_perio(self, ctx: Ctx, pid: str, age_group: str) -> bool:
        meta = self.meta(ctx)
        if pid in meta["perio"]:
            return bool(meta["perio"][pid])
        is_perio = False
        if age_group != "child":
            gen = ctx.keyed("do.clin.perio", pid)
            is_perio = bool(gen.random() < self.cfg.clinical.perio_patient_share)
        meta["perio"][pid] = is_perio
        return is_perio

    def _estimated_patient(self, proc: Procedure, qty: int, payer_id_: str) -> int:
        gross = proc.fee * qty
        payer = self.payer_by_id[payer_id_]
        if payer.financial_class == "CASH" or proc.code in payer.not_covered:
            return gross
        allowed = round(proc.fee * payer.fee_factor) * qty
        if payer.financial_class == "MCD":
            return 0
        cov = self.cfg.billing.coverage_pct[proc.category]
        return allowed - round(allowed * cov)

    # -- rendering attribution ------------------------------------------------

    def _provider_on_duty(self, ctx: Ctx, fid: str, service_date: date, role: str) -> str | None:
        intervals = self.wf.bookable_intervals(ctx, fid, service_date, role)
        pids = sorted({pid for pid, _s, _e in intervals})
        if not pids:
            return None
        booked = self.sched.meta(ctx)["booked"]

        def load(pid: str) -> int:
            return sum(b[1] - b[0] for b in booked.get(f"{pid}|{service_date.isoformat()}", []))

        return min(pids, key=lambda pid: (load(pid), pid))

    def _renderer(
        self,
        ctx: Ctx,
        fid: str,
        service_date: date,
        proc: Procedure,
        booked_provider: str,
        booked_role: str,
    ) -> str | None:
        if booked_role in proc.roles:
            return booked_provider
        for role in ("dentist", "hygienist"):
            if role in proc.roles:
                return self._provider_on_duty(ctx, fid, service_date, role)
        return None

    @staticmethod
    def _draw_tooth(gen: np.random.Generator, tooth_kind: str) -> str | None:
        if tooth_kind == "tooth":
            return f"#{int(gen.integers(1, 33))}"
        if tooth_kind == "quadrant":
            return str(["UR", "UL", "LR", "LL"][int(gen.integers(0, 4))])
        if tooth_kind == "arch":
            return str(["UA", "LA"][int(gen.integers(0, 2))])
        return None

    # -- emitters ------------------------------------------------------------

    def _emit_plan(self, ctx: Ctx, tpl_id: str, at: datetime, op: str) -> None:
        plan = self.meta(ctx)["plans"][tpl_id]
        updated = _next_version(plan, at)
        ctx.emit(
            "treatment_plan",
            {
                "treatment_plan_id": tpl_id,
                "patient_id": plan["patient"],
                "facility_id": plan["fid"],
                "diagnosing_provider_id": plan["provider"],
                "encounter_id": plan["enc"],
                "presented_at": _dt(plan["presented_us"]),
                "status": plan["status"],
                "_op": op,
                "source_created_at": _dt(plan["created_us"]),
                "source_updated_at": updated,
            },
        )

    def _emit_item(self, ctx: Ctx, tpi_id: str, at: datetime, op: str) -> None:
        item = self.meta(ctx)["items"][tpi_id]
        updated = _next_version(item, at)
        ctx.emit(
            "treatment_plan_item",
            {
                "treatment_plan_item_id": tpi_id,
                "treatment_plan_id": item["plan"],
                "procedure_id": item["proc_id"],
                "tooth_or_area": item["tooth"],
                "quantity": item["qty"],
                "estimated_fee_cents": item["est_fee"],
                "estimated_patient_cents": item["est_pat"],
                "status": item["status"],
                "decided_at": _dt(item["decided_us"]) if item["decided_us"] is not None else None,
                "scheduled_appointment_id": item["appt"],
                "completed_procedure_performed_id": item["completed_pp"],
                "_op": op,
                "source_created_at": _dt(item["created_us"]),
                "source_updated_at": updated,
            },
        )

    def _emit_performed(
        self,
        ctx: Ctx,
        *,
        enc_id: str,
        proc_id: str,
        proc: Procedure,
        rendering: str,
        tooth: str | None,
        qty: int,
        tpi_id: str | None,
        service_date: date,
        checked_out_at: datetime,
        recorded_at: datetime,
        performed_lines: list[dict[str, Any]],
    ) -> str:
        pp_id = self._alloc(ctx, "procedure_performed")
        gross = proc.fee * qty
        performed_lines.append(
            {
                "procedure_performed_id": pp_id,
                "encounter_id": enc_id,
                "procedure_id": proc_id,
                "procedure_code": proc.code,
                "category": proc.category,
                "rendering_provider_id": rendering,
                "tooth_or_area": tooth,
                "quantity": qty,
                "gross_charge_cents": gross,
                "treatment_plan_item_id": tpi_id,
                "service_date": service_date,
                "occurred_at": checked_out_at,
                "recorded_at": recorded_at,
            }
        )
        ctx.emit(
            "procedure_performed",
            {
                "procedure_performed_id": pp_id,
                "encounter_id": enc_id,
                "procedure_id": proc_id,
                "rendering_provider_id": rendering,
                "tooth_or_area": tooth,
                "quantity": qty,
                "gross_charge_cents": gross,
                "treatment_plan_item_id": tpi_id,
                "service_date": service_date,
                "occurred_at": checked_out_at,
                "recorded_at": recorded_at,
            },
        )
        return pp_id

    def _set_plan_status(self, ctx: Ctx, tpl_id: str, status: str, at: datetime) -> None:
        plan = self.meta(ctx)["plans"][tpl_id]
        ctx.transition("treatment_plan", tpl_id, status)
        plan["status"] = status
        self._emit_plan(ctx, tpl_id, at, op="U")

    def _set_item_status(
        self,
        ctx: Ctx,
        tpi_id: str,
        status: str,
        at: datetime,
        *,
        appt: str | None = None,
        completed_pp: str | None = None,
    ) -> None:
        item = self.meta(ctx)["items"][tpi_id]
        ctx.transition("treatment_plan_item", tpi_id, status)
        item["status"] = status
        item["appt"] = appt
        if completed_pp is not None:
            item["completed_pp"] = completed_pp
        self._emit_item(ctx, tpi_id, at, op="U")

    def _maybe_complete_plan(self, ctx: Ctx, tpl_id: str, at: datetime) -> None:
        meta = self.meta(ctx)
        plan = meta["plans"].get(tpl_id)
        if plan is None or plan["status"] != "open":
            return
        statuses = [meta["items"][tid]["status"] for tid in plan["items"]]
        if all(s in ("completed", "declined") for s in statuses) and "completed" in statuses:
            self._set_plan_status(ctx, tpl_id, "completed", at)

    # -- appointment completion ----------------------------------------------

    def on_appointment_completed(
        self,
        ctx: Ctx,
        aid: str,
        appt: dict[str, Any],
        arrived_at: datetime,
        completed_at: datetime,
    ) -> None:
        enc_id = self._alloc(ctx, "encounter")
        gen = ctx.keyed("do.clin.enc", enc_id)
        lo, hi = self.cfg.clinical.chart_close_lag_minutes
        lag_min = int(gen.integers(lo, hi + 1))
        checked_in_at = arrived_at
        checked_out_at = completed_at
        recorded_at = completed_at + timedelta(minutes=lag_min)
        service_date = checked_out_at.astimezone(ctx.home_tz).date()
        enc_info: dict[str, Any] = {
            "encounter_id": enc_id,
            "appointment_id": aid,
            "patient_id": appt["patient"],
            "facility_id": appt["fid"],
            "provider_id": appt["provider"],
            "checked_in_at": checked_in_at,
            "checked_out_at": checked_out_at,
            "recorded_at": recorded_at,
            "service_date": service_date,
        }
        ctx.emit(
            "encounter",
            {
                "encounter_id": enc_id,
                "appointment_id": aid,
                "patient_id": appt["patient"],
                "facility_id": appt["fid"],
                "provider_id": appt["provider"],
                "checked_in_at": checked_in_at,
                "checked_out_at": checked_out_at,
                "occurred_at": checked_out_at,
                "recorded_at": recorded_at,
            },
        )
        performed_lines: list[dict[str, Any]] = []
        if appt["type"] == "restorative":
            self._complete_restorative(
                ctx, enc_id, aid, appt, service_date, checked_out_at, recorded_at, performed_lines
            )
        else:
            self._record_routine(
                ctx,
                enc_id,
                aid,
                appt,
                service_date,
                checked_out_at,
                recorded_at,
                performed_lines,
                gen,
            )
        for listener in self.encounter_listeners:
            listener(ctx, enc_info, performed_lines)

    def _complete_restorative(
        self,
        ctx: Ctx,
        enc_id: str,
        aid: str,
        appt: dict[str, Any],
        service_date: date,
        checked_out_at: datetime,
        recorded_at: datetime,
        performed_lines: list[dict[str, Any]],
    ) -> None:
        meta = self.meta(ctx)
        item_ids = meta["appt_items"].pop(aid, [])
        booked_role = self.wf.meta(ctx)["providers"][appt["provider"]]["role"]
        for tpi_id in item_ids:
            item = meta["items"].get(tpi_id)
            if item is None:
                continue
            proc = self.proc_by_id[item["proc_id"]]
            rendering = self._renderer(
                ctx, appt["fid"], service_date, proc, appt["provider"], booked_role
            )
            if rendering is None:
                # No eligible provider today (e.g. periodontic treatment with no
                # hygienist on duty): return the item to the accepted backlog.
                self._set_item_status(ctx, tpi_id, "accepted", recorded_at, appt=None)
                continue
            pp_id = self._emit_performed(
                ctx,
                enc_id=enc_id,
                proc_id=item["proc_id"],
                proc=proc,
                rendering=rendering,
                tooth=item["tooth"],
                qty=item["qty"],
                tpi_id=tpi_id,
                service_date=service_date,
                checked_out_at=checked_out_at,
                recorded_at=recorded_at,
                performed_lines=performed_lines,
            )
            self._set_item_status(
                ctx, tpi_id, "completed", recorded_at, appt=aid, completed_pp=pp_id
            )
            self._maybe_complete_plan(ctx, item["plan"], recorded_at)
        if not item_ids:
            # Defensive: a completed restorative visit always posts >= 1 line.
            proc = self.proc_by_code["RES-01"][1]
            self._emit_performed(
                ctx,
                enc_id=enc_id,
                proc_id=self.proc_by_code["RES-01"][0],
                proc=proc,
                rendering=appt["provider"],
                tooth=None,
                qty=1,
                tpi_id=None,
                service_date=service_date,
                checked_out_at=checked_out_at,
                recorded_at=recorded_at,
                performed_lines=performed_lines,
            )

    def _record_routine(
        self,
        ctx: Ctx,
        enc_id: str,
        aid: str,
        appt: dict[str, Any],
        service_date: date,
        checked_out_at: datetime,
        recorded_at: datetime,
        performed_lines: list[dict[str, Any]],
        gen: np.random.Generator,
    ) -> None:
        meta = self.meta(ctx)
        booked_role = self.wf.meta(ctx)["providers"][appt["provider"]]["role"]
        age_group = self._age_group(ctx, appt["patient"], service_date)
        is_perio = self._is_perio(ctx, appt["patient"], age_group)
        for item in self.cfg.clinical.visit_templates[appt["type"]]:
            if item.age_groups is not None and age_group not in item.age_groups:
                continue
            if item.perio_only and not is_perio:
                continue
            if item.non_perio_only and is_perio:
                continue
            if gen.random() >= item.probability:
                continue
            proc_id, proc = self.proc_by_code[item.code]
            rendering = self._renderer(
                ctx, appt["fid"], service_date, proc, appt["provider"], booked_role
            )
            if rendering is None:
                continue  # e.g. an exam skipped when no dentist is on duty
            self._emit_performed(
                ctx,
                enc_id=enc_id,
                proc_id=proc_id,
                proc=proc,
                rendering=rendering,
                tooth=None,
                qty=item.quantity,
                tpi_id=None,
                service_date=service_date,
                checked_out_at=checked_out_at,
                recorded_at=recorded_at,
                performed_lines=performed_lines,
            )
        exam_line = next(
            (
                line
                for line in performed_lines
                if line["procedure_code"] in self.cfg.clinical.exam_codes
            ),
            None,
        )
        if exam_line is None:
            return
        diagnosing_dentist = exam_line["rendering_provider_id"]
        fgen = ctx.keyed("do.clin.findings", enc_id)
        mult = self.cfg.clinical.urgent_finding_multiplier if appt["type"] == "urgent" else 1.0
        diagnosed: list[tuple[Any, int, str | None]] = []
        for fspec in self.cfg.clinical.findings:
            cat = self.proc_by_code[fspec.code][1].category
            p = min(
                0.95,
                fspec.probability * mult * finding_multiplier(ctx, self.org, appt["fid"], cat),
            )
            if fgen.random() < p:
                qty = int(fgen.integers(1, fspec.max_quantity + 1))
                tooth = self._draw_tooth(fgen, fspec.tooth_kind)
                diagnosed.append((fspec, qty, tooth))
        if not diagnosed:
            return
        tpl_id = self._alloc(ctx, "treatment_plan")
        ctx.track("treatment_plan", tpl_id)
        plan_state: dict[str, Any] = {
            "patient": appt["patient"],
            "fid": appt["fid"],
            "provider": diagnosing_dentist,
            "enc": enc_id,
            "presented_us": to_us(checked_out_at),
            "created_us": to_us(recorded_at),
            "upd_us": to_us(recorded_at),
            "status": "open",
            "items": [],
            "never_sched": False,
        }
        meta["plans"][tpl_id] = plan_state
        self._emit_plan(ctx, tpl_id, recorded_at, op="I")
        payer = self.sched.meta(ctx)["patients"][appt["patient"]][1]
        for fspec, qty, tooth in diagnosed:
            proc_id, proc = self.proc_by_code[fspec.code]
            tpi_id = self._alloc(ctx, "treatment_plan_item")
            ctx.track("treatment_plan_item", tpi_id)
            item_state: dict[str, Any] = {
                "plan": tpl_id,
                "proc_id": proc_id,
                "code": fspec.code,
                "tooth": tooth,
                "qty": qty,
                "est_fee": proc.fee * qty,
                "est_pat": self._estimated_patient(proc, qty, payer),
                "status": "presented",
                "decided_us": None,
                "appt": None,
                "completed_pp": None,
                "created_us": to_us(recorded_at),
                "upd_us": to_us(recorded_at),
                "retried": False,
            }
            meta["items"][tpi_id] = item_state
            plan_state["items"].append(tpi_id)
            self._emit_item(ctx, tpi_id, recorded_at, op="I")
        d_lo, d_hi = self.cfg.clinical.decision_days
        delay = int(fgen.integers(d_lo, d_hi + 1))
        if delay == 0:
            self._decide_plan(ctx, tpl_id, recorded_at + timedelta(minutes=5), request_today=False)
        else:
            decide_day = (service_date + timedelta(days=delay)).isoformat()
            meta["decide_on"].setdefault(decide_day, []).append(tpl_id)

    # -- decisions and restorative booking ------------------------------------

    def on_day_start(self, ctx: Ctx) -> None:
        self._process_decisions(ctx, ctx.day)
        self._process_restorative_requests(ctx, ctx.day)
        self._prune(ctx)

    def _process_decisions(self, ctx: Ctx, day: date) -> None:
        meta = self.meta(ctx)
        for tpl_id in meta["decide_on"].pop(day.isoformat(), []):
            plan = meta["plans"].get(tpl_id)
            if plan is None or plan["status"] != "open":
                continue
            self._decide_plan(ctx, tpl_id, ctx.local_dt(day, time(9, 0)), request_today=True)

    def _process_restorative_requests(self, ctx: Ctx, day: date) -> None:
        meta = self.meta(ctx)
        for tpl_id in meta["request_on"].pop(day.isoformat(), []):
            self._request_plan_visits(ctx, tpl_id)

    def _decide_plan(
        self, ctx: Ctx, tpl_id: str, decided_at: datetime, request_today: bool
    ) -> None:
        meta = self.meta(ctx)
        plan = meta["plans"].get(tpl_id)
        if plan is None or plan["status"] != "open":
            return
        presented = [
            tid
            for tid in plan["items"]
            if meta["items"].get(tid) is not None and meta["items"][tid]["status"] == "presented"
        ]
        if not presented:
            return
        dgen = ctx.keyed("do.clin.decide", tpl_id)
        any_accepted = False
        for tpi_id in presented:
            item = meta["items"][tpi_id]
            proc = self.proc_by_id[item["proc_id"]]
            base = self.cfg.clinical.acceptance_base[proc.category]
            p_accept = max(
                self.cfg.clinical.acceptance_min_probability,
                base - self.cfg.clinical.acceptance_cost_elasticity * item["est_pat"],
            ) * acceptance_multiplier(ctx, self.org, plan["fid"], proc.category)
            new_status = "accepted" if dgen.random() < p_accept else "declined"
            item["decided_us"] = to_us(decided_at)
            self._set_item_status(ctx, tpi_id, new_status, decided_at)
            if new_status == "accepted":
                any_accepted = True
        if not any_accepted:
            self._set_plan_status(ctx, tpl_id, "closed", decided_at)
            return
        never_sched = bool(dgen.random() < self.cfg.clinical.accepted_never_scheduled_share)
        plan["never_sched"] = never_sched
        if not never_sched:
            if request_today:
                meta["request_on"].setdefault(ctx.day.isoformat(), []).append(tpl_id)
            else:
                meta["request_on"].setdefault((ctx.day + timedelta(days=1)).isoformat(), []).append(
                    tpl_id
                )

    def _request_plan_visits(self, ctx: Ctx, tpl_id: str) -> None:
        meta = self.meta(ctx)
        plan = meta["plans"].get(tpl_id)
        if plan is None or plan["status"] != "open":
            return
        unscheduled = [
            tid
            for tid in plan["items"]
            if meta["items"].get(tid) is not None
            and meta["items"][tid]["status"] == "accepted"
            and meta["items"][tid]["appt"] is None
        ]
        unscheduled.sort(
            key=lambda tid: (self.finding_priority.get(meta["items"][tid]["code"], 10), tid)
        )
        max_min = self.cfg.clinical.max_restorative_visit_minutes
        visits: list[list[str]] = []
        batch: list[str] = []
        batch_min = 0
        for tid in unscheduled:
            m = self.proc_by_id[meta["items"][tid]["proc_id"]].minutes * meta["items"][tid]["qty"]
            if batch and batch_min + m > max_min:
                visits.append(batch)
                batch = [tid]
                batch_min = m
            else:
                batch.append(tid)
                batch_min += m
        if batch:
            visits.append(batch)
        grid = self.cfg.scheduling.grid_minutes
        for visit_idx, item_ids in enumerate(visits):
            raw_min = sum(
                self.proc_by_id[meta["items"][tid]["proc_id"]].minutes * meta["items"][tid]["qty"]
                for tid in item_ids
            )
            duration = ((min(raw_min, 120) + grid - 1) // grid) * grid
            rgen = ctx.keyed("do.clin.req", tpl_id, ctx.day.toordinal(), visit_idx)
            h0, h1 = self.cfg.scheduling.request_hours
            at_us = to_us(
                ctx.local_dt(ctx.day, time(int(rgen.integers(h0, h1)), int(rgen.integers(0, 60))))
            )
            channel = _weighted(rgen, self.cfg.scheduling.channels["restorative"])
            fac = self.org.facilities[self.sched.key_of[plan["fid"]]]
            aid = self.sched._request(
                ctx,
                at_us=at_us,
                patient=plan["patient"],
                fac=fac,
                atype="restorative",
                channel=channel,
                is_new=False,
                recall_id=None,
                treatment_plan_id=tpl_id,
                duration_minutes=duration,
            )
            if aid is not None:
                meta["appt_items"][aid] = item_ids
                booked_at = _dt(at_us)
                for tid in item_ids:
                    self._set_item_status(ctx, tid, "scheduled", booked_at, appt=aid)

    # -- cancellations / no-shows / reschedules --------------------------------

    def on_appointment_outcome(
        self,
        ctx: Ctx,
        aid: str,
        appt: dict[str, Any],
        code: str,
        at: datetime,
        resched_to: str | None,
    ) -> None:
        if appt["type"] != "restorative":
            return
        meta = self.meta(ctx)
        item_ids = meta["appt_items"].pop(aid, [])
        if not item_ids:
            return
        if code == "RSC" and resched_to is not None:
            meta["appt_items"][resched_to] = item_ids
            for tid in item_ids:
                item = meta["items"].get(tid)
                if item is not None and item["status"] == "scheduled":
                    item["appt"] = resched_to
                    self._emit_item(ctx, tid, at, op="U")
            return
        for tid in item_ids:
            item = meta["items"].get(tid)
            if item is not None and item["status"] == "scheduled":
                self._set_item_status(ctx, tid, "accepted", at, appt=None)
        retryable = [
            tid
            for tid in item_ids
            if meta["items"].get(tid) is not None and not meta["items"][tid]["retried"]
        ]
        if retryable:
            for tid in retryable:
                meta["items"][tid]["retried"] = True
            tpl_id = meta["items"][retryable[0]]["plan"]
            rerequest_day = (ctx.day + timedelta(days=self.cfg.clinical.rerequest_days)).isoformat()
            meta["request_on"].setdefault(rerequest_day, []).append(tpl_id)

    # -- pruning ---------------------------------------------------------------

    def _prune(self, ctx: Ctx) -> None:
        meta = self.meta(ctx)
        lifecycle = ctx.state.meta.get(ctx.LIFECYCLE_KEY, {})
        plans_lc = lifecycle.get("treatment_plan", {})
        items_lc = lifecycle.get("treatment_plan_item", {})
        done = [
            tpl_id
            for tpl_id, plan in meta["plans"].items()
            if plan["status"] in ("completed", "closed")
        ]
        for tpl_id in done:
            plan = meta["plans"].pop(tpl_id)
            for tpi_id in plan["items"]:
                meta["items"].pop(tpi_id, None)
                items_lc.pop(tpi_id, None)
            plans_lc.pop(tpl_id, None)
