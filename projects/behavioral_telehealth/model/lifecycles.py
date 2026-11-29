"""Telehealth lifecycle machines (ADR-008).

Machines: intake, scheduling_request, appointment, offer, waitlist_entry, claim.
"""

from __future__ import annotations

from common.simulation.state_machine import LifecycleMachine

INTAKE = LifecycleMachine(
    name="intake",
    states={"in_progress", "completed", "abandoned"},
    transitions={
        "in_progress": {"completed", "abandoned"},
        "completed": set(),
        "abandoned": set(),
    },
    initial="in_progress",
)

SCHEDULING_REQUEST = LifecycleMachine(
    name="scheduling_request",
    states={"open", "offered", "waitlisted", "booked", "closed"},
    transitions={
        "open": {"offered", "waitlisted", "closed"},
        "offered": {"booked", "waitlisted", "open"},
        "waitlisted": {"open", "booked", "closed"},
        "booked": set(),
        "closed": set(),
    },
    initial="open",
)

APPOINTMENT = LifecycleMachine(
    name="appointment",
    states={
        "scheduled",
        "confirmed",
        "rescheduled",
        "cancelled_patient",
        "cancelled_provider",
        "late_cancel",
        "completed",
        "no_show",
    },
    transitions={
        "scheduled": {
            "confirmed",
            "rescheduled",
            "cancelled_patient",
            "cancelled_provider",
            "completed",
            "no_show",
        },
        "confirmed": {
            "rescheduled",
            "cancelled_patient",
            "cancelled_provider",
            "late_cancel",
            "completed",
            "no_show",
        },
        "rescheduled": {"confirmed", "cancelled_patient", "completed", "no_show"},
    },
    initial="scheduled",
)

WAITLIST_ENTRY = LifecycleMachine(
    name="waitlist_entry",
    states={"waiting", "booked", "abandoned", "timeout", "ineligible"},
    transitions={
        "waiting": {"booked", "abandoned", "timeout", "ineligible"},
        "booked": set(),
        "abandoned": set(),
        "timeout": set(),
        "ineligible": set(),
    },
    initial="waiting",
)

CLAIM = LifecycleMachine(
    name="claim",
    states={
        "draft",
        "submitted",
        "clearinghouse_accepted",
        "clearinghouse_rejected",
        "adjudicated",
        "denied",
        "corrected",
        "resubmitted",
        "paid",
        "partially_paid",
        "appealed",
        "written_off",
        "closed",
    },
    transitions={
        "draft": {"submitted"},
        "submitted": {"clearinghouse_accepted", "clearinghouse_rejected", "adjudicated", "denied"},
        "clearinghouse_accepted": {"adjudicated", "denied"},
        "clearinghouse_rejected": {"corrected", "closed"},
        "adjudicated": {"paid", "partially_paid", "denied"},
        "denied": {"corrected", "appealed", "written_off", "closed"},
        "corrected": {"resubmitted"},
        "resubmitted": {"adjudicated", "paid", "denied"},
        "paid": {"closed"},
        "partially_paid": {"closed"},
        "appealed": {"paid", "denied", "closed"},
        "written_off": set(),
        "closed": set(),
    },
    initial="draft",
)

MACHINES = {m.name: m for m in (INTAKE, SCHEDULING_REQUEST, APPOINTMENT, WAITLIST_ENTRY, CLAIM)}
