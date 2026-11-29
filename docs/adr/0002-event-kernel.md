# ADR-0002: Serializable event-calendar kernel replaces SimPy

Status: Accepted (PLAN §4, ADR-002; owner decision D-4).

## Context

- SimPy models entities as generator coroutines, which cannot be serialized.
  Resuming across processes would require re-hydrating processes into
  equivalent suspension points, and tie-breaking by SimPy's internal event IDs
  would differ across day boundaries.
- SPEC §3 asks to "evaluate whether each technology is necessary".

## Decision

Implement `common/simulation/kernel.py` with:

- `ScheduledEvent(at_us, priority, seq, kind, key, payload)` — frozen, totally
  ordered by `(at_us, priority, seq)`.
- `EventCalendar`: heap of scheduled events, cancel tombstones, and
  `to_frame()`/`from_frame()` round-trip for persistence.
- Priority classes (same-timestamp ordering is part of the contract):

  | Priority | Class |
  |---|---|
  | 10 | Releases (discharge, bed-clean-complete, slot release, shift end) |
  | 20 | State-changing completions |
  | 30 | Resource assignment attempts |
  | 40 | Arrivals and new requests |
  | 50 | Scheduled future publications |
  | 90 | Snapshots and observation |

- Resource queues (beds, EVS cleaners, transfer slots) are explicit state
  tables ordered by `(priority, requested_at_us, seq)`. Assignment is a
  deterministic `try_assign(resource_pool, queue)` invoked after every release
  and every new request.
- Handlers are pure functions of `(ctx, event)`: no globals, no wall clock, no
  unkeyed RNG.

## Alternatives rejected

SimPy with process re-hydration at day boundaries: suspension points are
implicit in code, tie ordering depends on internal event IDs, and every process
must be rewritten as a resumable state machine anyway.

## Consequences

`simpy` is removed from `pyproject.toml`.
