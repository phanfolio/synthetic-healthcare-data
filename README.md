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

The engine simulates the organization first, then derives imperfect source-system data from that
simulation. The clean simulation is always kept as **ground truth**, so every flaw in the delivered
data is deliberate, logged, and checkable.

```text
                                    Configure
┌───────────────────────────────────────────────────────────────────────────────┐
│ Define the organization to simulate and the business rules it follows         │
│ - Organization profile: archetype, markets, population, and time period       │
│ - YAML config: every assumption, version-controlled and tagged by provenance  │
│ - Scenarios and defect rates: stress cases and how messy the output should be │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                     Simulate
┌───────────────────────────────────────────────────────────────────────────────┐
│ Generate organization data and walk it through realistic events over time     │
│ - Synthea: realistic patient histories                                        │
│ - State machines: life-cycle events and transitions                           │
│ - Seeded RNG streams: reproducible randomization                              │
│ - Ground truth: the clean simulation state, kept untouched                    │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                       Emit
┌───────────────────────────────────────────────────────────────────────────────┐
│ Translate the simulated events into records from separate source systems      │
│ - Adapters: one per source system, each with its own schema                   │
│ - Formats: Parquet, CSV, and NDJSON extracts                                  │
│ - Timestamps: when an event happened vs. when it was recorded                 │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                     Degrade
┌───────────────────────────────────────────────────────────────────────────────┐
│ Inject the flaws real source systems have, leaving the clean copy intact      │
│ - Duplicates: repeated records and replayed batches                           │
│ - Bad values: nulls, mixed categories, and inconsistent date formats          │
│ - Timing defects: late, delayed, and out-of-order events                      │
│ - Configurable rates: how often each defect occurs is set in YAML             │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                      Verify
┌───────────────────────────────────────────────────────────────────────────────┐
│ Check the data holds together and tell real bugs from injected defects        │
│ - Structural: schemas, data types, required fields, and unique keys           │
│ - Temporal: event ordering, effective dates, and non-overlapping assignments  │
│ - Referential integrity: every reference points to a record that exists       │
│ - Statistical: realistic distributions, trends, and correlations              │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                     Deliver
┌───────────────────────────────────────────────────────────────────────────────┐
│ Hand over the data, a clean reference copy, and a record of what was done     │
│ - Source files: the imperfect records downstream pipelines ingest             │
│ - Ground truth: the clean copy to check downstream results against            │
│ - Defect manifest: a ledger of every injected flaw                            │
│ - Validation reports: results for both the clean and the degraded data        │
│ - Generation manifest: seed, config hash, record counts, and checksums        │
└───────────────────────────────────────────────────────────────────────────────┘
```

Ground truth ships separately from the source files and exists only to validate downstream
results. It never feeds an analytics pipeline's inputs.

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
