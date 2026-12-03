"""M4b tests: claims, adjustments, payments, allocations, refunds and the ledger.

Small fixture (tests/fixtures/dental_small.yaml), 20 days from 2025-01-01, with
compressed adjudication/payment/refund lags and inflated denial, partial-payment
and small-balance rates so every revenue-cycle path fires. The runner wires the
full engine (org -> workforce -> scheduling -> clinical -> finance); the
finance slice is driven by ``ClinicalFlows``' encounter-completion listener.

NOTE: this module imports ``ClinicalFlows`` (built in the M4a slice,
``model/clinical.py``). It assumes the clinical constructor is
``ClinicalFlows(cfg, org, workforce, scheduling)`` and exposes ``on_day_start``
(and, if present, ``on_day_end``), mirroring the other flow classes.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import polars as pl
import pytest

from common.engine.runner import ProjectRunner
from common.engine.truth import materialize
from projects.dental_outpatient.model.lifecycles import CLAIM_MACHINE
from projects.dental_outpatient.tests.test_org import LAST, _runner
from projects.dental_outpatient.tests.test_workforce import _all_versions

TZ = ZoneInfo("America/Chicago")


@pytest.fixture(scope="module")
def runner(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    return _runner(tmp_path_factory.mktemp("dental_fin"))


def _truth(runner: ProjectRunner, entity: str, as_of: date = LAST) -> pl.DataFrame:
    return materialize(runner, as_of, entity)


def _local_date(frame: pl.DataFrame, col: str) -> pl.Series:
    return frame[col].dt.convert_time_zone(str(TZ)).dt.date()


# ---------------------------------------------------------------------------
# ledger and cash reconciliation (exact cents)


def test_ledger_reconciliation_exact_cents(runner: ProjectRunner) -> None:
    pp = _truth(runner, "procedure_performed")
    adj = _truth(runner, "adjustment")
    alloc = _truth(runner, "payment_allocation")
    assert pp.height > 0 and adj.height > 0 and alloc.height > 0

    adj_sum = adj.group_by("procedure_performed_id").agg(pl.col("amount_cents").sum().alias("adj"))
    alloc_sum = alloc.group_by("procedure_performed_id").agg(
        pl.col("amount_cents").sum().alias("alloc")
    )
    joined = (
        pp.select("procedure_performed_id", "gross_charge_cents")
        .join(adj_sum, on="procedure_performed_id", how="left")
        .join(alloc_sum, on="procedure_performed_id", how="left")
        .with_columns(pl.col("adj").fill_null(0), pl.col("alloc").fill_null(0))
        .with_columns(
            (pl.col("gross_charge_cents") - pl.col("adj") - pl.col("alloc")).alias("open_balance")
        )
    )
    assert (joined["open_balance"] >= 0).all()
    # Some lines settle exactly to zero, others age as A/R.
    assert (joined["open_balance"] == 0).any()
    assert (joined["open_balance"] > 0).any()


def test_payment_and_refund_reconciliation_exact_cents(runner: ProjectRunner) -> None:
    payments = _truth(runner, "payment")
    allocs = _truth(runner, "payment_allocation")
    refunds = _truth(runner, "refund")
    assert payments.height > 0 and allocs.height > 0 and refunds.height > 0

    alloc_sum = allocs.group_by("payment_id").agg(pl.col("amount_cents").sum().alias("allocated"))
    ref_sum = refunds.group_by("payment_id").agg(pl.col("amount_cents").sum().alias("refunded"))
    joined = (
        payments.select("payment_id", "payer_type", "amount_cents", "posted_at")
        .join(alloc_sum, on="payment_id", how="left")
        .join(ref_sum, on="payment_id", how="left")
        .with_columns(pl.col("allocated").fill_null(0), pl.col("refunded").fill_null(0))
    )
    assert (joined["allocated"] + joined["refunded"] <= joined["amount_cents"]).all()

    # Refunds link to a patient payment and are strictly positive and later.
    rj = refunds.join(
        payments.select(
            pl.col("payment_id"), pl.col("payer_type"), pl.col("posted_at").alias("pay_posted")
        ),
        on="payment_id",
        how="left",
    )
    assert rj.height == refunds.height
    assert (rj["payer_type"] == "patient").all()
    assert (rj["amount_cents"] > 0).all()
    assert (rj["posted_at"] >= rj["pay_posted"]).all()


# ---------------------------------------------------------------------------
# coverage, coinsurance and Medicaid rules


def test_claim_coverage_coinsurance_and_medicaid_rules(runner: ProjectRunner) -> None:
    claims = _truth(runner, "claim")
    cl = _truth(runner, "claim_line")
    patients = _truth(runner, "patient")
    payers = _truth(runner, "payer")
    fees = _truth(runner, "fee_schedule")
    pp = _truth(runner, "procedure_performed")
    adj = _truth(runner, "adjustment")
    assert claims.height > 0 and cl.height > 0

    # Self-pay patients never appear on a claim.
    cash = payers.filter(pl.col("financial_class") == "CASH")
    cash_patients = patients.filter(pl.col("payer_id").is_in(cash["payer_id"].to_list()))
    assert claims.join(cash_patients.select("patient_id"), on="patient_id").height == 0

    # Non-covered procedures never appear on a claim line.
    cl_proc = cl.join(claims.select("claim_id", "payer_id"), on="claim_id").join(
        pp.select("procedure_performed_id", "procedure_id"), on="procedure_performed_id"
    )
    non_covered = fees.filter(~pl.col("is_covered")).select("payer_id", "procedure_id")
    assert cl_proc.join(non_covered, on=["payer_id", "procedure_id"], how="inner").height == 0

    # Medicaid claim lines carry zero patient responsibility once adjudicated,
    # and denied Medicaid lines are written off (never billed).
    mcd_cl = (
        cl.join(claims.select("claim_id", "payer_id"), on="claim_id")
        .join(payers.select("payer_id", "financial_class"), on="payer_id")
        .filter(pl.col("financial_class") == "MCD")
    )
    adjudicated_mcd = mcd_cl.filter(pl.col("line_status") != "pending")
    assert adjudicated_mcd.height > 0
    assert (adjudicated_mcd["patient_responsibility_cents"] == 0).all()
    denied_mcd = mcd_cl.filter(pl.col("line_status") == "denied")
    assert denied_mcd.height > 0
    denial_wo = adj.filter(pl.col("adjustment_type") == "denial_write_off")
    assert set(denied_mcd["claim_line_id"].to_list()) <= set(
        denial_wo["claim_line_id"].drop_nulls().to_list()
    )

    # Paid PPO/DHMO lines reconcile allowed + contractual == charge and
    # insurer + patient == allowed.
    ppo_dhmo = payers.filter(pl.col("financial_class").is_in(["PPO", "DHMO"]))
    paid_pd = (
        cl.join(claims.select("claim_id", "payer_id"), on="claim_id")
        .join(ppo_dhmo.select("payer_id"), on="payer_id")
        .filter(pl.col("line_status") == "paid")
    )
    assert paid_pd.height > 0
    contractual = (
        adj.filter(pl.col("adjustment_type") == "contractual")
        .group_by("claim_line_id")
        .agg(pl.col("amount_cents").sum().alias("contractual_cents"))
    )
    joined = paid_pd.join(contractual, on="claim_line_id", how="left").with_columns(
        pl.col("contractual_cents").fill_null(0)
    )
    assert (joined["allowed_cents"] + joined["contractual_cents"] == joined["charge_cents"]).all()
    assert (
        joined["insurer_paid_cents"] + joined["patient_responsibility_cents"]
        == joined["allowed_cents"]
    ).all()


# ---------------------------------------------------------------------------
# lifecycle and chronology


def test_claim_lifecycle_and_chronology(runner: ProjectRunner) -> None:
    versions = _all_versions(runner, "claim").sort("claim_id", "source_updated_at", "_batch_id")
    for (_cid,), group in versions.group_by("claim_id", maintain_order=True):
        statuses = group["status"].to_list()
        assert statuses[0] == "submitted"
        for before, after in pairwise(statuses):
            assert after in CLAIM_MACHINE.transitions.get(before, set()), statuses

    claims = _truth(runner, "claim")
    pp = _truth(runner, "procedure_performed")
    svc = pp.group_by("encounter_id").agg(pl.col("service_date").min().alias("service_date"))
    cj = claims.join(svc, on="encounter_id", how="left")
    assert cj.height > 0
    assert (_local_date(cj, "submitted_at") >= cj["service_date"]).all()
    adjudicated = claims.filter(pl.col("adjudicated_at").is_not_null())
    assert adjudicated.height > 0
    assert (adjudicated["adjudicated_at"] >= adjudicated["submitted_at"]).all()

    cutoff = datetime.combine(LAST + timedelta(days=1), time(2, 0), tzinfo=TZ).astimezone(UTC)
    pp_svc = pp.select("procedure_performed_id", "service_date")
    for entity in ("adjustment", "payment_allocation"):
        frame = _truth(runner, entity)
        assert frame.height > 0
        assert (frame["posted_at"] < cutoff).all()
        joined = frame.join(pp_svc, on="procedure_performed_id", how="left")
        assert (_local_date(joined, "posted_at") >= joined["service_date"]).all()

    payments = _truth(runner, "payment")
    allocs = _truth(runner, "payment_allocation")
    assert (payments["posted_at"] < cutoff).all()
    min_svc = (
        allocs.join(pp_svc, on="procedure_performed_id")
        .group_by("payment_id")
        .agg(pl.col("service_date").min().alias("min_svc"))
    )
    linked = payments.join(min_svc, on="payment_id", how="left").filter(
        pl.col("min_svc").is_not_null()
    )
    assert (_local_date(linked, "posted_at") >= linked["min_svc"]).all()

    refunds = _truth(runner, "refund")
    assert (refunds["posted_at"] < cutoff).all()


# ---------------------------------------------------------------------------
# coverage of the whole event vocabulary


def test_all_adjustment_types_and_payment_types_occur(runner: ProjectRunner) -> None:
    adj = _truth(runner, "adjustment")
    assert {"contractual", "denial_write_off", "small_balance_write_off"} <= set(
        adj["adjustment_type"].to_list()
    )
    payments = _truth(runner, "payment")
    assert {"insurance", "patient"} <= set(payments["payer_type"].to_list())
    assert _truth(runner, "refund").height > 0
