# ADR-0006: Landing contract with table classes (CDC events, entities, snapshots, reference)

Status: Accepted (PLAN §4, ADR-006; binding detail in PLAN §5).

## Decision

- Each catalog entity declares `load_class ∈ {event, entity, snapshot, reference}`.
- Every landing row carries `_batch_id`, `_delivery_seq`, `_extracted_at`;
  entities additionally carry `_op` (I/U/D, full image).
- Daily batches are partitioned by delivery date and closed by a control
  record written **last** (`_SUCCESS` semantics for consumers).
- Exports are idempotent: re-running a day reproduces the same content hashes.

## Batch window rule

The batch for D includes rows whose class time (`recorded_at` for events,
`source_updated_at` for entities) falls in `[D 00:00, D+1 00:00)` local; minus
rows deferred by `late_arriving`; plus deferred rows whose release day is D;
plus snapshot/reference images due on D. A row's time is never later than its
batch cutoff (the leakage invariant).

## Amendment (2026-12-02): snapshot tables are re-sent weekly

The engine now delivers the contract's promise for `snapshot` tables: it keeps
the latest image per primary key in persisted state and, on each
`extract.snapshot_weekday`, replaces that day's rows with the full current image
(source timestamps unchanged; one row per key). Datasets declared
`snapshot_mode="periodic_row"` are exempt, because the model emits their new row
each period. This changes delivered output for the hospital and telehealth
projects: outputs bootstrapped before this change lack weekly images, and
`rebuild --from` on those outputs will report differences, so they should be
regenerated (re-init + advance).
