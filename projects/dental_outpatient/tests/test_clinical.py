"""M4a tests: encounters, performed procedures and treatment plans.

Small fixture, 20 days from 2025-01-01, with inflated finding, cancellation
and no-show rates so every clinical path fires.

``project.py`` is not wired to ``ClinicalFlows`` yet (the orchestrator wires it
after M4a and M4b land), so these tests build their own ``ProjectDefinition``
that layers ``ClinicalFlows`` on top of ``OrgFlows`` + ``WorkforceFlows`` +
``SchedulingFlows``.
"""

from __future__ import annotations

from itertools import pairwise

import polars as pl
import pytest

from common.engine.runner import ProjectRunner
from common.engine.truth import materialize
from projects.dental_outpatient.model.lifecycles import TREATMENT_PLAN_ITEM_MACHINE
from projects.dental_outpatient.tests.test_org import LAST, _runner
from projects.dental_outpatient.tests.test_workforce import _all_versions


@pytest.fixture(scope="module")
def runner(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    return _runner(tmp_path_factory.mktemp("dental_clin"))


def _truth(runner: ProjectRunner, entity: str) -> pl.DataFrame:
    return materialize(runner, LAST, entity)


# ---------------------------------------------------------------------------
# encounters


def test_one_encounter_per_completed_appointment(runner: ProjectRunner) -> None:
    encounters = _truth(runner, "encounter")
    appts = _truth(runner, "appointment")
    completed = appts.filter(pl.col("status_code") == "CMP")
    assert encounters.height > 0
    assert encounters.height == completed.height
    assert encounters["appointment_id"].n_unique() == encounters.height
    assert set(encounters["appointment_id"].to_list()) == set(completed["appointment_id"].to_list())
    assert (encounters["checked_in_at"] <= encounters["checked_out_at"]).all()
    assert (encounters["checked_out_at"] <= encounters["recorded_at"]).all()


def test_procedures_performed_only_on_completed_visits_and_roles_eligible(
    runner: ProjectRunner,
) -> None:
    pp = _truth(runner, "procedure_performed")
    encounters = _truth(runner, "encounter")
    providers = _truth(runner, "provider").select("provider_id", "provider_role")
    procedures = _truth(runner, "procedure").select(
        "procedure_id", "procedure_code", "list_fee_cents"
    )
    eligibility = _truth(runner, "procedure_role_eligibility").select(
        "procedure_id", "provider_role"
    )

    assert pp.height > 0
    # Every performed line belongs to a delivered encounter.
    assert set(pp["encounter_id"].to_list()) <= set(encounters["encounter_id"].to_list())
    # 100% of performed procedures are rendered by an eligible role.
    rendered = pp.join(
        providers.rename({"provider_id": "rendering_provider_id"}),
        on="rendering_provider_id",
    )
    rendered = rendered.join(eligibility, on=["procedure_id", "provider_role"])
    assert rendered.height == pp.height

    # Gross charge == list fee x quantity for every line.
    with_fee = pp.join(procedures, on="procedure_id")
    assert (
        with_fee["gross_charge_cents"] == with_fee["list_fee_cents"] * with_fee["quantity"]
    ).all()

    # Hygiene visits: exams by a dentist, cleanings by a hygienist.
    appts = _truth(runner, "appointment")
    hygiene = appts.filter(pl.col("appointment_type").is_in(["hygiene_recall", "new_patient"]))
    lines = (
        pp.join(encounters.select("encounter_id", "appointment_id"), on="encounter_id")
        .join(hygiene.select("appointment_id"), on="appointment_id")
        .join(procedures, on="procedure_id")
        .join(
            providers.rename({"provider_id": "rendering_provider_id"}), on="rendering_provider_id"
        )
    )
    exams = lines.filter(pl.col("procedure_code").is_in(["DIA-01", "DIA-02"]))
    cleanings = lines.filter(pl.col("procedure_code").is_in(["PRV-01", "PRV-02", "PER-02"]))
    assert exams.height > 0
    assert cleanings.height > 0
    assert (exams["provider_role"] == "dentist").all()
    assert (cleanings["provider_role"] == "hygienist").all()


# ---------------------------------------------------------------------------
# treatment plans


def test_treatment_plans_and_items_lifecycle_and_backlog(runner: ProjectRunner) -> None:
    plans = _truth(runner, "treatment_plan")
    items = _truth(runner, "treatment_plan_item")
    assert plans.height > 0
    assert set(plans["status"].to_list()) <= {"open", "completed", "closed"}
    assert {"presented", "accepted", "declined", "scheduled", "completed"} <= set(
        items["status"].to_list()
    )

    versions = _all_versions(runner, "treatment_plan_item").sort(
        "treatment_plan_item_id", "source_updated_at", "_batch_id"
    )
    for (_tpi,), group in versions.group_by("treatment_plan_item_id", maintain_order=True):
        codes = group["status"].to_list()
        for before, after in pairwise(codes):
            # A reschedule (RSC) re-emits the item in the same 'scheduled' state
            # with a new appointment link; only status *changes* must be legal.
            if after != before:
                assert after in TREATMENT_PLAN_ITEM_MACHINE.transitions.get(before, set()), codes

    decided = items.filter(
        pl.col("status").is_in(["accepted", "declined", "scheduled", "completed"])
    )
    accepted = items.filter(pl.col("status").is_in(["accepted", "scheduled", "completed"]))
    rate = accepted.height / decided.height
    assert 0.2 < rate < 0.95

    backlog = items.filter(
        (pl.col("status") == "accepted") & (pl.col("scheduled_appointment_id").is_null())
    )
    assert backlog.height > 0
    assert backlog["estimated_fee_cents"].sum() > 0


def test_restorative_appointments_booked_with_dentists_and_complete_items(
    runner: ProjectRunner,
) -> None:
    appts = _truth(runner, "appointment")
    providers = _truth(runner, "provider").select("provider_id", "provider_role")
    restorative = appts.filter(pl.col("appointment_type") == "restorative")
    assert restorative.height > 0
    restorative = restorative.join(providers, on="provider_id")
    assert (restorative["provider_role"] == "dentist").all()
    # Cancelled/rescheduled (CXP/CXO/RSC) appointments free their slot, so only
    # occupying appointments may never overlap a colleague on the same provider.
    occupying = restorative.filter(pl.col("status_code").is_in(["SCH", "CNF", "ARR", "CMP", "BRK"]))
    for (_pid,), group in occupying.group_by("provider_id"):
        rows = group.sort("scheduled_start_at").to_dicts()
        for a, b in pairwise(rows):
            assert a["scheduled_end_at"] <= b["scheduled_start_at"], (a, b)

    requests = _truth(runner, "appointment_request").filter(
        pl.col("appointment_type") == "restorative"
    )
    assert requests.height > 0
    assert requests["treatment_plan_id"].null_count() == 0

    items = _truth(runner, "treatment_plan_item")
    done = items.filter(pl.col("status") == "completed")
    assert done.height > 0
    assert done["scheduled_appointment_id"].null_count() == 0
    assert done["completed_procedure_performed_id"].null_count() == 0
    pp = _truth(runner, "procedure_performed").select(
        "procedure_performed_id", pl.col("treatment_plan_item_id").alias("pp_tpi")
    )
    linked = done.join(
        pp, left_on="completed_procedure_performed_id", right_on="procedure_performed_id"
    )
    assert linked.height == done.height
    assert (linked["treatment_plan_item_id"] == linked["pp_tpi"]).all()
