# ADR-0012: Defects are injected per batch, stateful, and reconciled

Status: Accepted (PLAN §4, ADR-012; catalog of 13 types in PLAN §5.6).

## Decision

- Defects are applied to each clean batch to produce the delivered batch.
- Stateful defects keep a persisted `defect_state` in the checkpoint: deferred
  rows for late arrival, scheduled schema-drift activations, replay queue.
- Defect randomness comes from `keyed("defects.<type>", entity, batch_date)`.
- The defect manifest is keyed by business key, not file position (§5.6.3), and
  is always written, even when empty.
- PKs are never nulled; defects never violate ground-truth state machines.
- Validation reconciles every landing finding to a manifest row: an
  unexplained finding is a generation bug (SPEC §26 "separate failures").
- Real operational problems (legitimate denials, capacity shortages, LWBS,
  A11/A13 corrections, appointment edits, patient moves) are ground truth, not
  defects; the manifest lists only injected representation defects.
