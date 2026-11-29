# ADR-0001: Day-stepped live-forward engine; bootstrap equals N steps

Status: Accepted (PLAN §4, ADR-001). Binding; no escape hatch.

## Context

SPEC §21 requires incremental generation that preserves state and doesn't
regenerate everything. The pre-existing code was one-shot: a single
`generate()` over a fixed period, with a `generate_incremental` that only
batched arrival draws and wrote nothing.

## Decision

Each project implements `advance_one_day(state, day) -> (state', emissions)`:

- Bootstrap is `init(start_date)` followed by repeated `advance_one_day`
  through the target date.
- The daily job is the same call for the next day.
- There is **no** separate historical code path.

## Consequences

- Continuity holds by construction: day N+1 consumes exactly the state day N
  produced.
- Acceptance test: N days with a disk round-trip of state between every day
  (separate processes) must give **byte-identical data content** to N days in
  one process.
- Content is compared by canonical row hashes (determinism harness, PLAN §9.2),
  not file bytes, because Parquet metadata can embed library versions.
