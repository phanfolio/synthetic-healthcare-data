# ADR-0007: Ground truth and latent outputs

Status: Accepted (PLAN §4, ADR-007).

## Decision

- `ground_truth/` mirrors landing (same entity schemas, same batch
  partitioning) **without** defects, and adds:
  - `ground_truth/latent/<name>/batch_date=D/…` — hidden variables (true acuity,
    no-show propensity, acceptance coefficients, routing policy parameters, LOS
    draws, readmission hazard multipliers);
  - `ground_truth/scenarios/scenario_log.parquet` — which scenario was active,
    when, with what magnitude.
- Ground truth and landing are siblings, never nested. Operations (PLAN §11)
  keep ground truth in a separate bucket/prefix with no read grant to
  ingestion roles.
- `shd truth --as-of D --entity X` materializes the current state of entity X
  as of D from ground-truth batches; used by validation and consumer emulation.
