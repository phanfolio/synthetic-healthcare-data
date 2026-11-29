# ADR-0003: Keyed (counter-based) randomness; no long-lived sequential streams

Status: Accepted (PLAN §4, ADR-003).

## Context

Sequential RNG streams make outcomes depend on how much was drawn before,
which couples days and entities and complicates checkpointing.

## Decision

`RNGManager.keyed(name, *key)` builds a `Generator` from
`SeedSequence([master, _entropy(name), *map(_key_entropy, key)])`:

- **Entity-lifetime parameters** come from `keyed("<domain>.<attr>", entity_id)`
  at creation (no-show propensity, LOS units, preference vectors, acceptance
  coefficients).
- **Daily counts** come from `keyed("<domain>.daily_count", day.toordinal(), segment)`.
- **Event-level draws** come from `keyed("<domain>.<event>", entity_id, occurrence_index)`.
- Faker is seeded per entity via `derive_seed(f"faker.{entity_type}:{entity_id}")`
  or drawn pooled, keyed by entity index.
- Checkpoints therefore contain **no RNG state**. `rng.stream()` remains only
  for tests and non-engine code.

## Enforcement

A test greps `common/engine`, `projects/*/engine` and `projects/*/model` for
`.stream(` and fails on any match (CO-10 also fixed: hospital
`PatientGenerator` used to be seeded with the raw master seed).

## Performance

Constructing a `Generator` costs ~10–30 µs. Cache per `(name, key)` within a
single `run_day` call only; never across days.

## Escape hatch

Vectorized daily draws for very large tables may use one `keyed(name, day)`
generator per day and draw arrays.
