# Synthetic Healthcare Data

[![Docs](https://img.shields.io/badge/docs-phanfolio.github.io-blue?logo=materialformkdocs&logoColor=white)](https://phanfolio.github.io/synthetic-healthcare-data/)

A reusable engine for generating realistic, relationally consistent, longitudinal synthetic
healthcare data. Instead of emitting independently randomized rows, it simulates the operational
business processes of a healthcare organization — scheduling, credentialing, insurance, admissions,
bed management, workforce, and revenue cycle — and exports the resulting records as if they came
from real, imperfect source systems.

The two projects in this repo are **archetypes**, not real companies:

| Project | Simulates |
|---|---|
| `behavioral_telehealth` | A multi-state, telehealth-oriented outpatient psychiatry organization |
| `hospital_system` | A multi-facility hospital system spanning inpatient, emergency, specialty, and ambulatory care |

## Architecture

Data flows top to bottom: configure the rules, simulate the organization's activity, emit
source-system records, add the imperfections real systems have, verify, and deliver.

```text
┌─────────────────────────────────────────────────────────────┐
│ Configure                                                   │
│ what to simulate and the business rules driving it          │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ Simulate                                                    │
│ walk each organization through realistic events over time   │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ Emit                                                        │
│ write events out as separate source-system records          │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ Degrade                                                     │
│ layer in the imperfections real systems have                │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ Verify                                                      │
│ check structure, timing, and business rules                 │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ Deliver                                                     │
│ source files, clean ground truth, and reports               │
└─────────────────────────────────────────────────────────────┘
```

## Why

Downstream analytics (warehouses, dbt pipelines, BI dashboards, predictive and prescriptive models,
conversational analytics) need data that reflects how healthcare organizations actually operate. Flat,
independently randomized CSVs do not. This project generates the *upstream source data* — the
transactional records, events, snapshots, and reference tables — from which those analytics derive
meaningful metrics.

## Design principles

- Generate **source-system data**, not dimensional models or precomputed KPIs.
- Preserve entity relationships and referential integrity.
- Model temporal dependencies, event lifecycles, and state transitions.
- Reproduce runs exactly through configurable random seeds and named RNG streams.
- Externalize every business assumption into version-controlled YAML with a provenance tag.
- Distinguish simulated **ground truth** from imperfect, defect-injected source representations.
- Keep each project's population, identifiers, and logic fully independent.

## Repository layout

```
synthetic-healthcare-data/
├── common/                     # org-agnostic engine
│   ├── config/                 #   Pydantic config models, YAML loader, assumption registry
│   ├── schemas/                #   dataset/field specs, timestamp semantics
│   ├── generators/             #   shared generators (planned)
│   ├── simulation/             #   RNG manager, event log, state store, state machine, checkpoint
│   ├── exporters/              #   Parquet/CSV/NDJSON writers, generation manifest
│   ├── validation/             #   structural/temporal/referential checks, validation report
│   └── utilities/              #   time modeling, identity mapping
├── projects/                   # one profile per simulated organization (archetype slugs)
│   ├── behavioral_telehealth/
│   └── hospital_system/
├── reference_data/             # external reference data, calibration, provenance manifests
├── outputs/                    # generated artifacts (gitignored; skeleton kept via .gitkeep)
├── scripts/                    # CLI entrypoints (planned)
├── tests/                      # cross-project integration tests
└── docs/                       # documentation (future GitHub Pages site)
```

## Status

| Phase | Scope | State |
|---|---|---|
| 0 | Research & architecture | Done |
| 1 | Shared generation foundation | Done |
| 2 | Behavioral telehealth MVP | TBD |
| 3 | Hospital system MVP | TBD |
| 4 | Operational complexity (DES, scenarios, defects, incremental) | TBD |
| 5 | Handoff (validated datasets for downstream platforms) | TBD |

### What exists today (Phase 1)

- Config: `RunConfig`, `SimulationPeriod`, `SeedConfig`, `Assumption` / `AssumptionRegistry`
  (tagged `empirical` / `derived` / `simplified` / `hypothetical` / `stress`), YAML loading, config hashing.
- Simulation primitives: deterministic name-keyed `RNGManager`, append-only `EventLog`
  (`occurred_at` vs `recorded_at`), `StateStore`, `StateMachine`, `Checkpoint` save/load.
- Schemas & validation: `DatasetSpec` / `FieldSpec`, structural, temporal, referential, and
  interval-overlap checks, `ValidationReport`.
- Export: `Exporter` (Parquet/CSV/NDJSON/JSON), `GenerationManifest`, file checksums.
- Utilities: tz-aware `SimClock`, internal/external identity mapping.

## Getting started

Prerequisites: [`uv`](https://docs.astral.sh/uv/) and Python 3.11+.

```bash
uv sync            # create the environment and install dependencies (dev tools included)
uv run pytest      # run the test suite
uv run ruff check . # lint
uv run ruff format . # format
```

## Roadmap (planned — not yet implemented)

- [ ] Synthea integration for longitudinal clinical records (Java runtime, bundled via Docker).
- [ ] Reference-data sourcing and calibration (ACS, NPPES, HRSA, SAMHSA, CDC, HCUP, BLS, CMS SynPUF).
- [ ] Behavioral telehealth generators: intake, providers/licensing, insurance networks, scheduling
      slots, appointments, encounters, claims.
- [ ] Hospital system generators: facilities/beds, staffing, ADT, bed management, discharge
      coordination, finance.
- [ ] Discrete-event simulation (SimPy) for hospital patient flow and capacity.
- [ ] Historical bootstrap + incremental generation with checkpoints.
- [ ] Scenario configuration and intentional data-quality defect injection (with a defect manifest).
- [ ] `scripts/` CLI entrypoints (`generate`, `validate`, `export`, `incremental`).
- [ ] `.python-version` pinning for reproducible environments.

## Documentation (planned)

Documentation will be hosted as a GitHub Pages site, generated from the `docs/` directory
(docs-as-code; tooling TBD — e.g. MkDocs Material or Jekyll). Planned pages:

- Data source registry (provenance, versions, licensing).
- Business-process and event-lifecycle documentation.
- Entity-relationship diagrams.
- Source-system data dictionaries (grains, keys, nullability, timestamp semantics).
- Simulation assumption registry.
- Validation methodology and example records.

## Non-goals (this repository)

This project does **not** implement the downstream analytical applications — no warehouse
infrastructure, dbt transformations, dimensional models, dashboards, recommendation engines,
forecasting models, or optimization algorithms. Those are consumers of the generated data.

## License

TBD.
