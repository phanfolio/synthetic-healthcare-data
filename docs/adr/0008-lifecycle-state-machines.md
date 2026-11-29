# ADR-0008: Lifecycle state machines are enforced

Status: Accepted (PLAN §4, ADR-008).

## Decision

`common/simulation/state_machine.py` is adopted. Every mutable entity's status
column has a declared machine in its project's `model/lifecycles.py`:

- telehealth: appointment, scheduling_request, offer, waitlist_entry, claim, intake;
- hospital: encounter, bed, bed_request, discharge_plan, planned_shift.

Handlers change status only through `ctx.transition(...)`. An illegal
transition raises in ground truth. Defects cannot create illegal transitions,
though out-of-order delivery can make them appear so downstream. The machines
are rendered as Mermaid in docs from the same definitions.
