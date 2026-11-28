# Synthetic Healthcare Data

Synthetic healthcare data generation infrastructure for multiple simulated organizations.

Generates realistic, relationally consistent, longitudinal, multi-source synthetic healthcare datasets from
simulated operational business processes — not independently randomized rows. Intended to feed downstream
analytics platforms (warehouse, dbt, BI, ML, optimization, conversational analytics).

## Layout

- `common/` — org-agnostic engine (config, schemas, generators, simulation, exporters, validation, utilities)
- `projects/` — one profile per simulated organization (archetype slugs, e.g. `behavioral_telehealth`, `hospital_system`)
- `reference_data/` — external reference data, calibration distributions, provenance manifests
- `outputs/` — per-project outputs: source, reference, ground_truth, defects, checkpoints, validation, manifests
- `scripts/` — CLI entrypoints (generate / validate / export / incremental)
- `tests/` — cross-project integration tests
- `docs/` — source registry, data dictionaries, ER diagrams, assumption registry

## Status

Phase 0 (research & architecture) complete. Phase 1 (shared generation foundation) pending.
