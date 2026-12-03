"""Dental outpatient lifecycle machines (ADR-008).

Every status change goes through ``Ctx.transition``, so an illegal move
(e.g. a location reopening after closure) raises in ground truth instead of
reaching the delivered data. Later milestones add appointment, treatment-plan
and claim machines here.
"""

from __future__ import annotations

from common.simulation.state_machine import LifecycleMachine

FACILITY_MACHINE = LifecycleMachine(
    name="facility",
    states={"planned", "open", "closed"},
    transitions={
        "planned": {"open", "closed"},
        "open": {"closed"},
    },
    initial="planned",
)

PROVIDER_MACHINE = LifecycleMachine(
    name="provider",
    states={"hired", "active", "terminated"},
    transitions={
        "hired": {"active", "terminated"},
        "active": {"terminated"},
    },
    initial="hired",
)

#: Practice-management status codes (see catalog.APPOINTMENT_STATUS_CODES):
#: SCH scheduled, CNF confirmed, ARR arrived, CMP completed, BRK broken
#: (no-show), CXP/CXO cancelled by patient/office, RSC rescheduled.
APPOINTMENT_MACHINE = LifecycleMachine(
    name="appointment",
    states={"SCH", "CNF", "ARR", "CMP", "BRK", "CXP", "CXO", "RSC"},
    transitions={
        "SCH": {"CNF", "ARR", "BRK", "CXP", "CXO", "RSC"},
        "CNF": {"ARR", "BRK", "CXP", "CXO", "RSC"},
        "ARR": {"CMP"},
    },
    initial="SCH",
)

RECALL_MACHINE = LifecycleMachine(
    name="recall",
    states={"pending", "scheduled", "completed", "lapsed"},
    transitions={
        "pending": {"scheduled", "lapsed"},
        # A cancelled or missed recall visit puts the recall back to pending.
        "scheduled": {"completed", "pending"},
    },
    initial="pending",
)

TREATMENT_PLAN_MACHINE = LifecycleMachine(
    name="treatment_plan",
    states={"open", "completed", "closed"},
    transitions={
        "open": {"completed", "closed"},
    },
    initial="open",
)

TREATMENT_PLAN_ITEM_MACHINE = LifecycleMachine(
    name="treatment_plan_item",
    states={"presented", "accepted", "declined", "scheduled", "completed"},
    transitions={
        "presented": {"accepted", "declined"},
        "accepted": {"scheduled"},
        # A cancelled or broken restorative visit returns the item to accepted.
        "scheduled": {"completed", "accepted"},
    },
    initial="presented",
)

CLAIM_MACHINE = LifecycleMachine(
    name="claim",
    states={"submitted", "adjudicated", "denied", "paid", "closed"},
    transitions={
        "submitted": {"adjudicated", "denied"},
        "adjudicated": {"paid", "closed"},
        "denied": {"closed"},
        "paid": {"closed"},
    },
    initial="submitted",
)

MACHINES: dict[str, LifecycleMachine] = {
    "facility": FACILITY_MACHINE,
    "provider": PROVIDER_MACHINE,
    "appointment": APPOINTMENT_MACHINE,
    "recall": RECALL_MACHINE,
    "treatment_plan": TREATMENT_PLAN_MACHINE,
    "treatment_plan_item": TREATMENT_PLAN_ITEM_MACHINE,
    "claim": CLAIM_MACHINE,
}
