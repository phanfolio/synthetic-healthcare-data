# Validation methodology

How the generated data is verified (PLAN §9). All checks run on ground truth
unless noted; the fast suite stays under three minutes.

## Tiers

- **Unit** (`tests/engine/`, `tests/`): kernel, RNG, IDs, writers, defect
  types, state machines, checkpoints.
- **Model** (`tests/hospital/`, `tests/telehealth/`): per-project handler
  runs on small configs (`tests/fixtures/*_small.yaml`), 14-60 days.
- **Integration**: the determinism harness (§9.2) runs per-day subprocesses
  against the toy project in the fast suite; the real projects run it in
  the slow tier.
- **Slow** (`-m slow`): full-scale calibration bands, the staffing sweep,
  180/365-day runs.

## Determinism (§9.2)

Run A: 45 days in one process (memory-only checkpoints). Run B: the same
config with daily checkpoints, each day in a fresh subprocess
(`python -m scripts.shd advance --through <day>`). The harness asserts
equal canonical content hashes for every (entity, batch, delivery) in
landing, ground truth, latent and defects. Run C: `rebuild --from day 20`
asserts identical hashes for days 20-45. Seed sensitivity: seed+1 changes
≥ 90% of event-table hashes.

## Business-process invariants (§9.3)

Hospital: no overlapping bed assignments; no patient in two concurrent
inpatient beds; every admission follows registration; discharge follows
admission; a bed is never assigned while dirty/cleaning; requests are FIFO
within priority; employees never double-shifted; capacity snapshots
recompute from events; staffing cost ties to attendance hours exactly.

Telehealth: no provider double-booked (a released slot may be rebooked);
booked appointments satisfy hard constraints evaluated at booking time;
every encounter has a completed appointment; payments follow adjudication;
slot status changes only via `slot_event` and the entity image matches;
each waitlist entry exits at most once.

## Leakage (§9.4)

Every landing row's occurred/recorded/source_* timestamps are ≤ the batch
cutoff. Future-dated planned fields (elective case dates, published
shifts, slot starts) may appear only on rows whose publication predates the
cutoff. Latent outputs never appear in landing (catalog-tagged).

## Point-in-time reconstruction (§9.5)

The open-slot set at sampled instants, reconstructed from `slot` +
`slot_event`, must equal the engine's published-minus-booked history;
hospital census at sampled instants reconstructs from `bed_event`.

## Consumer emulation (§9.7)

DuckDB applies the documented recipe (see landing-contract.md) over
deliveries in order: control-gated ingestion, event append + dedupe on
`_delivery_seq`, entity merge by PK ordered by
`source_updated_at, _extracted_at, _delivery_seq`, `_op='D'` deletes,
snapshots as latest image, replays skipped. The result is compared to
`shd truth --as-of`.

## Reconciliation (M5-4)

Every landing catalog-check finding must map to a defect manifest row for
the same entity; unexplained findings fail. Ground truth must validate
with zero catalog errors.

## Statistical validation (§9.9)

Calibration bands (docs/calibration.md) are measured on the engine and
checked in the slow suite; scenario directional tests compare baseline vs
scenario windows on small configs in the fast tier.
