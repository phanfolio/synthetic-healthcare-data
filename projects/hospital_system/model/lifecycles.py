"""Hospital lifecycle machines (ADR-008).

Machines: encounter, bed, bed_request, discharge_plan, planned_shift.
"""

from __future__ import annotations

from common.simulation.state_machine import LifecycleMachine

ENCOUNTER = LifecycleMachine(
    name="encounter",
    states={
        "registered",
        "triaged",
        "in_ed",
        "boarding",
        "admitted",
        "medically_ready",
        "discharge_ordered",
        "discharged",
        "lwbs",
        "left_ama",
        "elective_scheduled",
        "cancelled",
    },
    transitions={
        "registered": {"triaged", "lwbs", "elective_scheduled"},
        "triaged": {"in_ed", "lwbs"},
        "in_ed": {"boarding", "discharged", "left_ama", "admitted"},
        "boarding": {"admitted"},
        "admitted": {"medically_ready", "left_ama"},
        "medically_ready": {"discharge_ordered", "left_ama"},
        "discharge_ordered": {"discharged"},
        "elective_scheduled": {"admitted", "cancelled"},
        # terminal states have no outgoing edges
    },
    initial="registered",
)

BED = LifecycleMachine(
    name="bed",
    states={
        "available",
        "occupied",
        "dirty",
        "cleaning",
        "blocked_maintenance",
        "unstaffed",
        "surge_open",
    },
    transitions={
        "available": {"occupied", "dirty", "blocked_maintenance", "unstaffed", "surge_open"},
        # A discharge during a maintenance closure sends the bed straight
        # out of service (the closure owns the bed; no EVS cycle).
        "occupied": {"dirty", "blocked_maintenance"},
        "dirty": {"cleaning"},
        "cleaning": {"available"},
        "blocked_maintenance": {"available"},
        "unstaffed": {"available"},
        "surge_open": {"occupied", "available"},
    },
    initial="available",
)

BED_REQUEST = LifecycleMachine(
    name="bed_request",
    states={"queued", "assigned", "cancelled"},
    transitions={
        "queued": {"assigned", "cancelled"},
        "assigned": set(),  # terminal
        "cancelled": set(),
    },
    initial="queued",
)

DISCHARGE_PLAN = LifecycleMachine(
    name="discharge_plan",
    states={"open", "barriers_open", "ordered", "discharged"},
    transitions={
        "open": {"barriers_open", "ordered"},
        "barriers_open": {"ordered"},
        "ordered": {"discharged"},
        "discharged": set(),
    },
    initial="open",
)

PLANNED_SHIFT = LifecycleMachine(
    name="planned_shift",
    states={"published", "cancelled"},
    transitions={"published": {"cancelled"}, "cancelled": set()},
    initial="published",
)

MACHINES = {m.name: m for m in (ENCOUNTER, BED, BED_REQUEST, DISCHARGE_PLAN, PLANNED_SHIFT)}
