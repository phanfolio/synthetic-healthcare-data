"""Claims, adjustments, payments, allocations and refunds (M4b revenue cycle).

The patient ledger is the spine: ``procedure_performed`` *is* the charge line
(gross), and every credit is an explicit signed transaction that hangs off it:

- ``adjustment`` (contractual, denial write-off, small-balance write-off,
  courtesy) reduces a line's open balance;
- ``payment`` + ``payment_allocation`` apply cash to lines (insurer remittance
  or patient check-out / statement payment);
- ``claim`` / ``claim_line`` record the payer's adjudication of covered lines;
- ``refund`` returns a patient's unapplied overpayment credit.

Invariants kept exact, in integer cents, at every instant (tests assert them):

- ``open_balance(line) = gross - sum(adjustments) - sum(allocations) >= 0``;
- ``sum(allocations(payment)) + sum(refunds(payment)) <= payment.amount``.

A patient check-out payment is an *estimate* of the patient share (noise from
``billing.estimate_error_sd``). It is allocated up to each line's expected
patient responsibility, so any over-estimate stays unapplied on the payment and
is refunded ``billing.refund_lag_days`` after adjudication instead of ever
pushing a line balance negative.

State lives in ``SimState.meta[FIN]`` and is JSON-native (ADR-004): dates as ISO
strings, instants as epoch microseconds, and only in-flight work (open lines,
open claims, pending daily queues) is retained; settled rows are pruned daily.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import numpy as np

from common.engine.clock import US, to_us
from common.engine.engine import Ctx
from common.utilities.ids import IdAllocator

from ..catalog import ID_PREFIXES
from ..config.models import DentalEngineConfig, Payer, Procedure
from .org import OrgFlows, payer_id, procedure_id
from .scheduling import SchedulingFlows

FIN = "fin"

# Local wall-clock hours at which each back-office action is recorded.
HOUR_SUBMIT_MIN = 8
HOUR_SUBMIT_MAX = 17
HOUR_ADJUDICATE = 11
HOUR_INS_PAY = 14
HOUR_REFUND = 15
HOUR_STATEMENT = 16
HOUR_WRITE_OFF = 17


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


class FinanceFlows:
    """Emits the revenue-cycle tables and keeps the patient ledger reconciled."""

    def __init__(
        self,
        cfg: DentalEngineConfig,
        org: OrgFlows,
        sched: SchedulingFlows,
        clin: Any,
    ) -> None:
        self.cfg = cfg
        self.org = org
        self.sched = sched
        self.bill = cfg.billing
        self.proc_by_id: dict[str, Procedure] = {
            procedure_id(i): p for i, p in enumerate(cfg.procedures)
        }
        self.payer_by_id: dict[str, Payer] = {payer_id(j): p for j, p in enumerate(cfg.payers)}
        self.fee_table: dict[tuple[str, str], tuple[bool, int]] = {}
        for j, payer in enumerate(cfg.payers):
            excluded = set(payer.not_covered)
            for i, proc in enumerate(cfg.procedures):
                covered = proc.code not in excluded
                allowed = round(proc.fee * payer.fee_factor) if covered else 0
                self.fee_table[(payer_id(j), procedure_id(i))] = (covered, allowed)
        clin.encounter_listeners.append(self.on_encounter_completed)

    # -- state ---------------------------------------------------------------

    @staticmethod
    def meta(ctx: Ctx) -> dict[str, Any]:
        meta: dict[str, Any] = ctx.state.meta.setdefault(FIN, {})
        for key in (
            "lines",
            "claims",
            "claim_lines",
            "payments",
            "submit_on",
            "adjudicate_on",
            "ins_pay_on",
            "refund_on",
            "statement_on",
            "small_bal_on",
        ):
            meta.setdefault(key, {})
        return meta

    @staticmethod
    def open_balance(line: dict[str, Any]) -> int:
        """A line's open balance; must never drop below zero."""
        return int(line["gross"]) - int(line["adj"]) - int(line["alloc"])

    def _alloc(self, ctx: Ctx, entity: str) -> str:
        return IdAllocator(ctx.state.counters, entity, ID_PREFIXES[entity]).next_id()

    # -- emission helpers ----------------------------------------------------

    def _post_adjustment(
        self,
        ctx: Ctx,
        pp_id: str,
        cl_id: str | None,
        adj_type: str,
        amount: int,
        at: datetime,
    ) -> None:
        ctx.emit(
            "adjustment",
            {
                "adjustment_id": self._alloc(ctx, "adjustment"),
                "procedure_performed_id": pp_id,
                "claim_line_id": cl_id,
                "adjustment_type": adj_type,
                "amount_cents": amount,
                "posted_at": at,
                "occurred_at": at,
                "recorded_at": at,
            },
        )

    def _post_payment(
        self,
        ctx: Ctx,
        *,
        payer_type: str,
        payer: str | None,
        patient: str | None,
        claim_id: str | None,
        method: str,
        amount: int,
        at: datetime,
    ) -> str:
        pay_id = self._alloc(ctx, "payment")
        self.meta(ctx)["payments"][pay_id] = {
            "patient": patient,
            "amount": amount,
            "allocated": 0,
            "refunded": 0,
            "posted_us": to_us(at),
        }
        ctx.emit(
            "payment",
            {
                "payment_id": pay_id,
                "payer_type": payer_type,
                "payer_id": payer,
                "patient_id": patient,
                "claim_id": claim_id,
                "method": method,
                "amount_cents": amount,
                "posted_at": at,
                "occurred_at": at,
                "recorded_at": at,
            },
        )
        return pay_id

    def _post_allocation(
        self, ctx: Ctx, payment_id: str, pp_id: str, amount: int, at: datetime
    ) -> None:
        self.meta(ctx)["payments"][payment_id]["allocated"] += amount
        ctx.emit(
            "payment_allocation",
            {
                "payment_allocation_id": self._alloc(ctx, "payment_allocation"),
                "payment_id": payment_id,
                "procedure_performed_id": pp_id,
                "amount_cents": amount,
                "posted_at": at,
                "occurred_at": at,
                "recorded_at": at,
            },
        )

    def _emit_claim(self, ctx: Ctx, claim_id: str, at: datetime, op: str) -> None:
        claim = self.meta(ctx)["claims"][claim_id]
        at = _next_version(claim, at)
        ctx.emit(
            "claim",
            {
                "claim_id": claim_id,
                "encounter_id": claim["enc"],
                "patient_id": claim["patient"],
                "payer_id": claim["payer"],
                "facility_id": claim["fid"],
                "submitted_at": _dt(claim["sub_us"]),
                "adjudicated_at": _dt(claim["adj_us"]) if claim["adj_us"] is not None else None,
                "status": claim["status"],
                "total_charge_cents": claim["total_charge"],
                "total_allowed_cents": claim["total_allowed"],
                "total_paid_cents": claim["total_paid"],
                "_op": op,
                "source_created_at": _dt(claim["created_us"]),
                "source_updated_at": at,
            },
        )

    def _emit_claim_line(self, ctx: Ctx, cl_id: str, at: datetime, op: str) -> None:
        cl = self.meta(ctx)["claim_lines"][cl_id]
        at = _next_version(cl, at)
        ctx.emit(
            "claim_line",
            {
                "claim_line_id": cl_id,
                "claim_id": cl["claim"],
                "procedure_performed_id": cl["pp_id"],
                "charge_cents": cl["charge"],
                "allowed_cents": cl["allowed"],
                "insurer_paid_cents": cl["ins_paid"],
                "patient_responsibility_cents": cl["pat_resp"],
                "line_status": cl["status"],
                "denial_reason": cl["denial_reason"],
                "_op": op,
                "source_created_at": _dt(cl["created_us"]),
                "source_updated_at": at,
            },
        )

    def _set_claim_status(self, ctx: Ctx, claim_id: str, status: str, at: datetime) -> None:
        ctx.transition("claim", claim_id, status)
        self.meta(ctx)["claims"][claim_id]["status"] = status
        self._emit_claim(ctx, claim_id, at, op="U")

    def _claim_lines_settled(self, ctx: Ctx, claim_id: str) -> bool:
        meta = self.meta(ctx)
        claim = meta["claims"][claim_id]
        return all(
            self.open_balance(meta["lines"][meta["claim_lines"][cid]["pp_id"]]) == 0
            for cid in claim["lines"]
        )

    def _maybe_close_claim(self, ctx: Ctx, claim_id: str, at: datetime) -> None:
        meta = self.meta(ctx)
        claim = meta["claims"][claim_id]
        if claim["status"] in ("adjudicated", "paid", "denied") and self._claim_lines_settled(
            ctx, claim_id
        ):
            self._set_claim_status(ctx, claim_id, "closed", at)

    # -- queues --------------------------------------------------------------

    def _queue_statement(
        self,
        ctx: Ctx,
        patient: str,
        line_ids: list[str],
        claim_id: str | None,
        stage: int,
        day: date,
    ) -> None:
        self.meta(ctx)["statement_on"].setdefault(day.isoformat(), []).append(
            {"patient": patient, "lines": line_ids, "stage": stage, "claim_id": claim_id}
        )

    def _queue_small_balance_after_lag(self, ctx: Ctx, pp_id: str, today: date) -> None:
        """Queue a small-balance write-off ``small_balance_days`` after service."""
        line = self.meta(ctx)["lines"][pp_id]
        svc = date.fromisoformat(line["service_date"])
        day = svc + timedelta(days=self.bill.small_balance_days)
        if day <= today:
            day = today + timedelta(days=1)
        self.meta(ctx)["small_bal_on"].setdefault(day.isoformat(), []).append(pp_id)

    # -- encounter completion (check-out) ------------------------------------

    def on_encounter_completed(
        self,
        ctx: Ctx,
        enc_info: dict[str, Any],
        performed_lines: list[dict[str, Any]],
    ) -> None:
        """Post the visit's charges, check-out payment and (maybe) claim."""
        meta = self.meta(ctx)
        pid = enc_info["patient_id"]
        payer_id_ = self.sched.meta(ctx)["patients"][pid][1]
        payer = self.payer_by_id[payer_id_]
        fc = payer.financial_class
        checkout_at = enc_info["recorded_at"]
        enc_id = enc_info["encounter_id"]
        service_date = enc_info["service_date"]

        covered: list[str] = []
        exp_pat: dict[str, int] = {}
        for ln in performed_lines:
            pp_id = ln["procedure_performed_id"]
            is_covered, allowed_single = self.fee_table[(payer_id_, ln["procedure_id"])]
            qty = int(ln["quantity"])
            gross = int(ln["gross_charge_cents"])
            ls: dict[str, Any] = {
                "enc": enc_id,
                "patient": pid,
                "payer": payer_id_,
                "fid": enc_info["facility_id"],
                "proc_id": ln["procedure_id"],
                "cat": ln["category"],
                "qty": qty,
                "gross": gross,
                "adj": 0,
                "alloc": 0,
                "service_date": ln["service_date"].isoformat(),
                "claim_id": None,
                "claim_line_id": None,
            }
            meta["lines"][pp_id] = ls
            if fc == "CASH":
                if self.bill.self_pay_courtesy_rate > 0:
                    disc = round(gross * self.bill.self_pay_courtesy_rate)
                    if disc > 0:
                        self._post_adjustment(ctx, pp_id, None, "courtesy", disc, checkout_at)
                        ls["adj"] += disc
                exp_pat[pp_id] = self.open_balance(ls)
            elif not is_covered:
                # Excluded from any claim; patient owes list (MCD never billed).
                if fc == "MCD":
                    self._post_adjustment(ctx, pp_id, None, "denial_write_off", gross, checkout_at)
                    ls["adj"] += gross
                    exp_pat[pp_id] = 0
                else:
                    exp_pat[pp_id] = gross
            else:
                covered.append(pp_id)
                allowed = allowed_single * qty
                if fc == "MCD":
                    exp_pat[pp_id] = 0
                else:
                    cov = self.bill.coverage_pct[ln["category"]]
                    exp_pat[pp_id] = allowed - round(allowed * cov)

        # Patient check-out payment (an estimate for insured visits).
        cgen = ctx.keyed("do.bill.checkout", enc_id)
        checkout_payment_id: str | None = None
        total_exp = sum(exp_pat.values())
        if total_exp > 0 and cgen.random() < self.bill.pay_at_checkout_rate:
            if fc in ("PPO", "DHMO"):
                noise = float(cgen.normal(0.0, self.bill.estimate_error_sd))
                collected = max(100, round(total_exp * max(0.2, 1.0 + noise)))
            else:
                # Self-pay: the price is known, so it is paid exactly.
                collected = total_exp
            if collected > 0:
                checkout_payment_id = self._post_payment(
                    ctx,
                    payer_type="patient",
                    payer=None,
                    patient=pid,
                    claim_id=None,
                    method=_weighted(cgen, self.bill.patient_method_weights),
                    amount=collected,
                    at=checkout_at,
                )
                remaining = collected
                for line_pp, share in exp_pat.items():
                    if remaining <= 0:
                        break
                    alloc = min(share, remaining)
                    if alloc > 0:
                        self._post_allocation(ctx, checkout_payment_id, line_pp, alloc, checkout_at)
                        meta["lines"][line_pp]["alloc"] += alloc
                        remaining -= alloc

        enc_line_ids = [ln["procedure_performed_id"] for ln in performed_lines]
        if covered:
            s_lo, s_hi = self.bill.claim_submit_lag_days
            sub_lag = int(cgen.integers(s_lo, s_hi + 1))
            entry = {
                "enc": enc_id,
                "patient": pid,
                "payer": payer_id_,
                "fid": enc_info["facility_id"],
                "service_date": service_date.isoformat(),
                "lines": covered,
                "checkout_payment": checkout_payment_id,
            }
            if sub_lag == 0:
                self._submit_claim(ctx, entry, checkout_at + timedelta(minutes=10))
            else:
                submit_day = service_date + timedelta(days=sub_lag)
                meta["submit_on"].setdefault(submit_day.isoformat(), []).append(entry)
        else:
            # No claim: patient owes list (CASH / non-covered). Bill the remainder.
            st_lo, st_hi = self.bill.patient_statement_lag_days
            lag = int(cgen.integers(st_lo, st_hi + 1))
            stmt_day = service_date + timedelta(days=lag)
            statement_lines: list[str] = []
            for pp_id in enc_line_ids:
                rem = self.open_balance(meta["lines"][pp_id])
                if rem <= 0:
                    continue
                if rem <= self.bill.small_balance_threshold_cents:
                    self._queue_small_balance_after_lag(ctx, pp_id, ctx.day)
                else:
                    statement_lines.append(pp_id)
            if statement_lines:
                self._queue_statement(ctx, pid, statement_lines, None, 1, stmt_day)

    # -- claim submission ----------------------------------------------------

    def _submit_claim(self, ctx: Ctx, entry: dict[str, Any], submit_at: datetime) -> None:
        meta = self.meta(ctx)
        claim_id = self._alloc(ctx, "claim")
        charges = 0
        claim_lines: list[str] = []
        for pp_id in entry["lines"]:
            line = meta["lines"][pp_id]
            cl_id = self._alloc(ctx, "claim_line")
            charge = line["gross"]
            charges += charge
            meta["claim_lines"][cl_id] = {
                "claim": claim_id,
                "pp_id": pp_id,
                "charge": charge,
                "allowed": None,
                "ins_paid": None,
                "pat_resp": None,
                "status": "pending",
                "denial_reason": None,
                "created_us": to_us(submit_at),
                "upd_us": to_us(submit_at),
            }
            line["claim_id"] = claim_id
            line["claim_line_id"] = cl_id
            self._emit_claim_line(ctx, cl_id, submit_at, op="I")
            claim_lines.append(cl_id)
        meta["claims"][claim_id] = {
            "enc": entry["enc"],
            "patient": entry["patient"],
            "payer": entry["payer"],
            "fid": entry["fid"],
            "sub_us": to_us(submit_at),
            "adj_us": None,
            "status": "submitted",
            "total_charge": charges,
            "total_allowed": None,
            "total_paid": None,
            "created_us": to_us(submit_at),
            "upd_us": to_us(submit_at),
            "lines": claim_lines,
            "checkout_payment": entry.get("checkout_payment"),
        }
        ctx.track("claim", claim_id)
        self._emit_claim(ctx, claim_id, submit_at, op="I")
        gen = ctx.keyed("do.bill.adj_lag", claim_id)
        fc = self.payer_by_id[entry["payer"]].financial_class
        a_lo, a_hi = self.bill.adjudication_lag_days[fc]
        adj_day = submit_at.astimezone(ctx.home_tz).date() + timedelta(
            days=max(1, int(gen.integers(a_lo, a_hi + 1)))
        )
        meta["adjudicate_on"].setdefault(adj_day.isoformat(), []).append(claim_id)

    # -- adjudication --------------------------------------------------------

    def _adjudicate_claim(self, ctx: Ctx, claim_id: str, today: date) -> None:
        meta = self.meta(ctx)
        claim = meta["claims"][claim_id]
        fc = self.payer_by_id[claim["payer"]].financial_class
        gen = ctx.keyed("do.bill.adjudicate", claim_id)
        adj_at = ctx.local_dt(today, time(HOUR_ADJUDICATE, int(gen.integers(0, 60))))

        for cl_id in claim["lines"]:
            cl = meta["claim_lines"][cl_id]
            line = meta["lines"][cl["pp_id"]]
            _, allowed_single = self.fee_table[(claim["payer"], line["proc_id"])]
            allowed = allowed_single * line["qty"]
            contractual = cl["charge"] - allowed
            if contractual > 0:
                self._post_adjustment(ctx, cl["pp_id"], cl_id, "contractual", contractual, adj_at)
                line["adj"] += contractual
            if gen.random() < self.bill.denial_rate[fc]:
                cl["status"] = "denied"
                cl["denial_reason"] = _weighted(gen, self.bill.denial_reason_weights)
                cl["allowed"] = allowed
                cl["ins_paid"] = 0
                if fc == "MCD":
                    cl["pat_resp"] = 0
                    rem = self.open_balance(line)
                    if rem > 0:
                        self._post_adjustment(
                            ctx, cl["pp_id"], cl_id, "denial_write_off", rem, adj_at
                        )
                        line["adj"] += rem
                else:
                    cl["pat_resp"] = allowed
            else:
                cl["status"] = "paid"
                cl["denial_reason"] = None
                cl["allowed"] = allowed
                if fc == "MCD":
                    ins_paid = allowed
                    pat_resp = 0
                else:
                    cov = self.bill.coverage_pct[line["cat"]]
                    ins_paid = round(allowed * cov)
                    pat_resp = allowed - ins_paid
                cl["ins_paid"] = ins_paid
                cl["pat_resp"] = pat_resp
            self._emit_claim_line(ctx, cl_id, adj_at, op="U")

        total_allowed = sum(meta["claim_lines"][cid]["allowed"] for cid in claim["lines"])
        total_ins = sum(meta["claim_lines"][cid]["ins_paid"] for cid in claim["lines"])
        all_denied = all(meta["claim_lines"][cid]["status"] == "denied" for cid in claim["lines"])
        claim["adj_us"] = to_us(adj_at)
        claim["total_allowed"] = total_allowed
        pay_day: date | None = None
        if all_denied:
            claim["total_paid"] = 0
            self._set_claim_status(ctx, claim_id, "denied", adj_at)
            if self._claim_lines_settled(ctx, claim_id):
                self._set_claim_status(ctx, claim_id, "closed", adj_at)
        else:
            self._set_claim_status(ctx, claim_id, "adjudicated", adj_at)
            if total_ins > 0:
                p_lo, p_hi = self.bill.insurance_payment_lag_days
                pay_day = today + timedelta(days=max(1, int(gen.integers(p_lo, p_hi + 1))))
                meta["ins_pay_on"].setdefault(pay_day.isoformat(), []).append(claim_id)
            else:
                claim["total_paid"] = 0
                self._set_claim_status(ctx, claim_id, "closed", adj_at)

        # Patient overpayment credit -> refund after adjudication.
        checkout_payment = claim.get("checkout_payment")
        if checkout_payment is not None:
            pay = meta["payments"].get(checkout_payment)
            if pay is not None and pay["amount"] - pay["allocated"] - pay["refunded"] > 0:
                r_lo, r_hi = self.bill.refund_lag_days
                ref_day = today + timedelta(days=max(1, int(gen.integers(r_lo, r_hi + 1))))
                meta["refund_on"].setdefault(ref_day.isoformat(), []).append(checkout_payment)

        # Remaining patient balance -> statement after the insurer has paid.
        residual: list[str] = []
        for cl_id in claim["lines"]:
            cl = meta["claim_lines"][cl_id]
            line = meta["lines"][cl["pp_id"]]
            expected_ins = cl["ins_paid"] if cl["ins_paid"] is not None else 0
            if self.open_balance(line) - expected_ins > 0:
                residual.append(cl["pp_id"])
        if residual:
            st_lo, st_hi = self.bill.patient_statement_lag_days
            stmt_day = today + timedelta(days=int(gen.integers(st_lo, st_hi + 1)))
            if pay_day is not None:
                stmt_day = max(stmt_day, pay_day + timedelta(days=1))
            self._queue_statement(ctx, claim["patient"], residual, claim_id, 1, stmt_day)

    # -- insurance payment ---------------------------------------------------

    def _process_insurance_payments(self, ctx: Ctx, today: date) -> None:
        meta = self.meta(ctx)
        for claim_id in meta["ins_pay_on"].pop(today.isoformat(), []):
            claim = meta["claims"].get(claim_id)
            if claim is None:
                continue
            gen = ctx.keyed("do.bill.ins_pay", claim_id)
            pay_at = ctx.local_dt(today, time(HOUR_INS_PAY, int(gen.integers(0, 60))))
            paid_lines = [
                meta["claim_lines"][cl_id]
                for cl_id in claim["lines"]
                if meta["claim_lines"][cl_id]["ins_paid"] > 0
            ]
            amount = sum(cl["ins_paid"] for cl in paid_lines)
            if amount <= 0:
                continue
            payment_id = self._post_payment(
                ctx,
                payer_type="insurance",
                payer=claim["payer"],
                patient=claim["patient"],
                claim_id=claim_id,
                method=_weighted(gen, self.bill.insurance_method_weights),
                amount=amount,
                at=pay_at,
            )
            for cl in paid_lines:
                line = meta["lines"][cl["pp_id"]]
                alloc_amt = min(cl["ins_paid"], self.open_balance(line))
                if alloc_amt > 0:
                    self._post_allocation(ctx, payment_id, cl["pp_id"], alloc_amt, pay_at)
                    line["alloc"] += alloc_amt
            claim["total_paid"] = amount
            self._set_claim_status(ctx, claim_id, "paid", pay_at)
            self._maybe_close_claim(ctx, claim_id, pay_at)

    # -- refunds -------------------------------------------------------------

    def _process_refunds(self, ctx: Ctx, today: date) -> None:
        meta = self.meta(ctx)
        for payment_id in meta["refund_on"].pop(today.isoformat(), []):
            pay = meta["payments"].get(payment_id)
            if pay is None:
                continue
            unapplied = pay["amount"] - pay["allocated"] - pay["refunded"]
            if unapplied <= 0:
                continue
            gen = ctx.keyed("do.bill.refund", payment_id)
            ref_at = ctx.local_dt(today, time(HOUR_REFUND, int(gen.integers(0, 60))))
            ctx.emit(
                "refund",
                {
                    "refund_id": self._alloc(ctx, "refund"),
                    "payment_id": payment_id,
                    "patient_id": pay["patient"],
                    "amount_cents": unapplied,
                    "reason": "patient_overpayment",
                    "posted_at": ref_at,
                    "occurred_at": ref_at,
                    "recorded_at": ref_at,
                },
            )
            pay["refunded"] += unapplied

    # -- patient statements --------------------------------------------------

    def _process_statements(self, ctx: Ctx, today: date) -> None:
        meta = self.meta(ctx)
        for item in meta["statement_on"].pop(today.isoformat(), []):
            pid = item["patient"]
            claim_id = item.get("claim_id")
            stage = item["stage"]
            active = [
                pp_id
                for pp_id in item["lines"]
                if pp_id in meta["lines"] and self.open_balance(meta["lines"][pp_id]) > 0
            ]
            if not active:
                continue
            billable = [
                pp_id
                for pp_id in active
                if self.open_balance(meta["lines"][pp_id]) > self.bill.small_balance_threshold_cents
            ]
            for pp_id in active:
                if pp_id not in billable:
                    self._queue_small_balance_after_lag(ctx, pp_id, today)
            if not billable:
                continue

            sgen = ctx.keyed("do.bill.stmt", pid, billable[0], stage, today.toordinal())
            if sgen.random() >= self.bill.patient_pay_rate:
                continue  # the balance ages (A/R).
            partial = stage == 1 and sgen.random() < self.bill.patient_partial_payment_share
            if partial:
                f_lo, f_hi = self.bill.patient_partial_fraction_range
                frac = float(sgen.uniform(f_lo, f_hi))
            else:
                frac = 1.0
            per_line = [
                max(1, round(self.open_balance(meta["lines"][pp_id]) * frac))
                if frac < 1.0
                else self.open_balance(meta["lines"][pp_id])
                for pp_id in billable
            ]
            total_pay = sum(per_line)
            pay_at = ctx.local_dt(today, time(HOUR_STATEMENT, int(sgen.integers(0, 60))))
            if total_pay > 0:
                payment_id = self._post_payment(
                    ctx,
                    payer_type="patient",
                    payer=None,
                    patient=pid,
                    claim_id=None,
                    method=_weighted(sgen, self.bill.patient_method_weights),
                    amount=total_pay,
                    at=pay_at,
                )
                for pp_id, amt in zip(billable, per_line, strict=True):
                    if amt > 0:
                        self._post_allocation(ctx, payment_id, pp_id, amt, pay_at)
                        meta["lines"][pp_id]["alloc"] += amt
                if claim_id is not None and claim_id in meta["claims"]:
                    self._maybe_close_claim(ctx, claim_id, pay_at)
            if partial:
                remaining = [
                    pp_id for pp_id in billable if self.open_balance(meta["lines"][pp_id]) > 0
                ]
                stage2 = [
                    pp_id
                    for pp_id in remaining
                    if self.open_balance(meta["lines"][pp_id])
                    > self.bill.small_balance_threshold_cents
                ]
                for pp_id in remaining:
                    if pp_id not in stage2:
                        self._queue_small_balance_after_lag(ctx, pp_id, today)
                if stage2:
                    next_day = today + timedelta(
                        days=int(
                            sgen.integers(
                                self.bill.patient_statement_lag_days[0],
                                self.bill.patient_statement_lag_days[1] + 1,
                            )
                        )
                    )
                    self._queue_statement(ctx, pid, stage2, claim_id, 2, next_day)

    # -- small-balance write-offs -------------------------------------------

    def _process_small_balances(self, ctx: Ctx, today: date) -> None:
        meta = self.meta(ctx)
        for pp_id in meta["small_bal_on"].pop(today.isoformat(), []):
            line = meta["lines"].get(pp_id)
            if line is None:
                continue
            rem = self.open_balance(line)
            if 0 < rem <= self.bill.small_balance_threshold_cents:
                wo_at = ctx.local_dt(today, time(HOUR_WRITE_OFF, 0))
                self._post_adjustment(
                    ctx, pp_id, line["claim_line_id"], "small_balance_write_off", rem, wo_at
                )
                line["adj"] += rem
                if line["claim_id"] is not None and line["claim_id"] in meta["claims"]:
                    self._maybe_close_claim(ctx, line["claim_id"], wo_at)

    # -- daily hook ----------------------------------------------------------

    def on_day_start(self, ctx: Ctx) -> None:
        today = ctx.day
        self._process_submissions(ctx, today)
        self._process_adjudications(ctx, today)
        self._process_insurance_payments(ctx, today)
        self._process_refunds(ctx, today)
        self._process_statements(ctx, today)
        self._process_small_balances(ctx, today)
        self._prune(ctx)

    def _process_submissions(self, ctx: Ctx, today: date) -> None:
        meta = self.meta(ctx)
        for entry in meta["submit_on"].pop(today.isoformat(), []):
            gen = ctx.keyed("do.bill.submit", entry["enc"])
            hour = int(gen.integers(HOUR_SUBMIT_MIN, HOUR_SUBMIT_MAX))
            minute = int(gen.integers(0, 60))
            self._submit_claim(ctx, entry, ctx.local_dt(today, time(hour, minute)))

    def _process_adjudications(self, ctx: Ctx, today: date) -> None:
        meta = self.meta(ctx)
        for claim_id in meta["adjudicate_on"].pop(today.isoformat(), []):
            if claim_id in meta["claims"]:
                self._adjudicate_claim(ctx, claim_id, today)

    # -- pruning -------------------------------------------------------------

    def _prune(self, ctx: Ctx) -> None:
        meta = self.meta(ctx)
        claims_lc = ctx.state.meta.get(ctx.LIFECYCLE_KEY, {}).get("claim", {})
        for pid in [
            p for p, s in meta["payments"].items() if s["amount"] <= s["allocated"] + s["refunded"]
        ]:
            del meta["payments"][pid]
        for cid in [c for c, s in meta["claims"].items() if s["status"] == "closed"]:
            for cl_id in meta["claims"][cid]["lines"]:
                meta["claim_lines"].pop(cl_id, None)
            del meta["claims"][cid]
            claims_lc.pop(cid, None)
        open_claims = set(meta["claims"])
        for pp_id in [
            p
            for p, s in meta["lines"].items()
            if self.open_balance(s) == 0
            and (s["claim_id"] is None or s["claim_id"] not in open_claims)
        ]:
            del meta["lines"][pp_id]
