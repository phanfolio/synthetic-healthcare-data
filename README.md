# Synthetic Healthcare Data

[![Docs](https://img.shields.io/badge/docs-phanfolio.github.io-blue?logo=materialformkdocs&logoColor=white)](https://phanfolio.github.io/synthetic-healthcare-data/)

**Realistic, made-up healthcare data, built to be a little messy on purpose.**

This project creates three pretend healthcare organizations on a computer and records
everything that "happens" to them, one day at a time: patients arriving, beds filling up,
nurses working shifts, appointments being booked, insurance claims being paid or denied.
It then hands that activity over as the files a real organization's software would
produce, including the kinds of mistakes real software makes.

Nobody in this data is real. Every patient, provider, and hospital is invented.

## Why make fake data?

Teams that build dashboards, forecasts, and data pipelines need realistic data to build
and test against. Real patient data is protected by privacy law and very hard to get.
Randomly generated spreadsheets are easy to get, but they are not useful: the rows do not
relate to each other, nothing follows a believable timeline, and everything is
suspiciously clean.

This project fills that gap. Think of it as a flight simulator for data teams: a safe
place to practice on something that behaves like the real thing.

## The three pretend organizations

|  | Hospital system | Behavioral telehealth | Dental outpatient |
|---|---|---|---|
| **What it is** | Three hospitals with about 530 beds in total | An outpatient mental-health practice that sees patients by video in five states | 17 general-dentistry clinics in five regions of one Texas metro area |
| **What happens** | Emergency visits, admissions, bed assignments, discharges, staffing, and costs | Patients sign up, get matched with a provider, book a visit, attend or miss it, and the practice bills insurance | Patients come back for cleanings, get exams and treatment plans, book fillings and crowns, and pay part of each bill while insurance pays the rest |
| **Realistic wrinkles** | Patients waiting in the ER for a bed, people leaving before being seen, scheduled surgeries, nurses calling out sick, planned bed closures | Providers licensed only in certain states, insurance networks, limited appointment slots, cancellations, no-shows, denied claims | Patients who skip their six-month cleaning, treatment that is recommended but never booked, overpayments that need refunds, a clinic moving to a different region, two new clinics opening |
| **Delivered so far** | About two years of daily data | About one year of daily data, 100 providers, and roughly 15,000 patients | About 18 months of daily data |

## How it works

The project simulates the organization first, and only then writes out the records.
The clean simulation is always kept as the **ground truth**, so every flaw in the
delivered data is deliberate, logged, and checkable.

```text
                                    Configure
┌───────────────────────────────────────────────────────────────────────────────┐
│ Describe the organization to simulate and the rules it follows                │
│ - Run file: which organization, which dates, which random seed                │
│ - Assumptions: every setting documented with units, source, and rationale     │
│ - Scenarios and defect rates: stress events, and how messy the output is      │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                     Simulate
┌───────────────────────────────────────────────────────────────────────────────┐
│ Step the organization forward one day at a time                               │
│ - Daily engine: morning tasks, the day's events in order, evening tasks       │
│ - Keyed randomness: each draw depends on its name, so any day replays exactly │
│ - Lifecycle rules: beds, visits, and claims move only through legal states    │
│ - Saved state: a checkpoint each day, so tomorrow starts where today ended    │
│ - Ground truth: the clean result, plus hidden traits like no-show tendency    │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                       Emit
┌───────────────────────────────────────────────────────────────────────────────┐
│ Turn the day's events into records from separate source systems               │
│ - Source systems: scheduling, admissions, workforce, finance, and so on       │
│ - Table types: events, entities, snapshots, and reference lists               │
│ - Timestamps: when something happened vs. when a system recorded it           │
│ - Formats: each system's native format, plus a Parquet copy of every file     │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                     Degrade
┌───────────────────────────────────────────────────────────────────────────────┐
│ Add the flaws real source systems have, leaving the clean copy intact         │
│ - Duplicates: repeated rows, re-sent days, and byte-identical replays         │
│ - Bad values: missing cells, mixed spellings and date formats, mismatched IDs │
│ - Timing: delayed, out-of-order, and late-arriving records, and corrections   │
│ - Structure: schema changes mid-stream and deliveries missing a table         │
│ - Rates: 13 defect types, each with its own configurable frequency            │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                      Verify
┌───────────────────────────────────────────────────────────────────────────────┐
│ Check the data holds together and explain every flaw found                    │
│ - Business rules: no double-booked beds, discharges follow admissions         │
│ - Reconciliation: every problem found traces to a logged defect, or is a bug  │
│ - No peeking: nothing is stamped later than the day it was delivered          │
│ - Replay test: the same seed gives identical files, even rebuilding old days  │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                     Deliver
┌───────────────────────────────────────────────────────────────────────────────┐
│ Hand over the daily batches, the clean answers, and a record of it all        │
│ - Landing batches: one folder per day, marked complete by a control file      │
│ - Ground truth: the clean copy to check downstream results against            │
│ - Defect manifest: a ledger of every injected flaw, keyed by business ID      │
│ - Handoff report: what the data can and cannot support, with measured results │
│ - Run records: seed, settings fingerprint, record counts, and checksums       │
└───────────────────────────────────────────────────────────────────────────────┘
```

Stages 2 to 5 repeat for every simulated day. A daily job only has to run "yesterday",
and the saved state lets it pick up exactly where the last run stopped.

### In plain words

1. **It simulates first.** The program plays out each day for the organization: who
   arrives, who gets a bed, who calls in sick, who misses an appointment. Every choice
   is "random", but the randomness is tied to names rather than order, so running the
   same day again always gives the same result.
2. **It keeps the clean answer.** The perfect version of what happened is saved as the
   ground truth. Nothing downstream is allowed to change it.
3. **It writes records the way real software would.** A hospital does not keep one big
   spreadsheet. It has a scheduling system, a bed-management system, a payroll system,
   and so on, each with its own tables. The project writes one set of files per system.
4. **It breaks things on purpose.** Real data arrives with duplicates, blanks, late
   records, and mismatched IDs. A copy of the files is damaged in controlled ways, and
   every change is written to a ledger.
5. **It checks its own work.** Rules like "nobody is in two beds at once" and "a discharge
   comes after an admission" are tested, and every problem found in the damaged copy
   must match a line in the ledger. A problem that is not in the ledger is a bug in
   the generator.

### Words you will see

| Term | Meaning |
|---|---|
| **Ground truth** | The clean, correct version of what the simulation produced |
| **Defect** | A flaw added on purpose to the delivered copy, such as a duplicate or a blank |
| **Batch** | One day's worth of delivered files, the way a nightly data feed would arrive |
| **Landing area** | The folder where a data team's tools pick up the delivered batches |
| **Seed** | A number that fixes the "randomness", so the same seed always gives the same data |
| **Checkpoint** | A saved snapshot of the simulated world at the end of a day |

### Messy on purpose

The delivered copy can contain 13 kinds of defects. A few examples:

| Defect | What it looks like |
|---|---|
| Duplicate | The same row appears twice, or a whole day is sent again |
| Missing value | A cell that should have a value is blank |
| Inconsistent spelling | "Emergency", "ER", and "emergency dept" for the same thing |
| Late arrival | A record shows up a few days after it should have |
| Mismatched ID | A patient is `PAT-123` in one system and `tpat-123` in another |
| Schema change | A system renames or adds a column partway through |

Real-world problems are **not** counted as defects. A denied insurance claim, a long ER
wait, or a patient leaving without being seen is part of the simulated reality, so it
belongs in the clean data too. The full list is in [docs/concepts/defects.md](docs/concepts/defects.md).

## What you get

Each project writes its output under `outputs/<project>/`:

```
landing/        the delivered batches, one folder per day (what a data team ingests)
ground_truth/   the clean answers, plus hidden traits such as no-show tendency
defects/        the ledger of every flaw that was added
state/          saved checkpoints, so the next day starts where the last one ended
manifests/      run records: seed, settings fingerprint, counts, and checksums
validation/     results of the checks
HANDOFF.md      a plain report of what the data can and cannot be used to answer
```

## Where things stand (2026-11-29)

Both projects have been generated through 2026-12-01 and verified.

- **Hospital:** 732 days of data across 3 facilities, including a planned bed-maintenance
  closure that is announced weeks ahead, and 56,639 injected defects.
- **Telehealth:** 367 days of data, 100 providers, a 15,187-patient starting panel, and
  84,717 injected defects.
- **Checks:** with defects turned off, a simulated downstream user rebuilds the clean data
  exactly. With defects on, every problem found traces back to the ledger. Re-running
  from an earlier day reproduces identical files on the first try.

The full record, including every bug the checks caught and how it was fixed, is in the
[execution log](docs/plans/execution-log.md).

## Honest limitations

- **The numbers are educated guesses.** Rates such as how often people miss appointments
  have not been calibrated against real-world statistics yet. Use this data to build
  and test pipelines, not to draw conclusions about real healthcare. Details:
  [docs/concepts/calibration.md](docs/concepts/calibration.md) and the
  [source registry](docs/source-registry.md).
- **Telehealth billing is only partly modeled.** Claims are simulated as a series of
  events (submitted, adjudicated, paid, written off), but the full billing tables are not
  built yet. This was a deliberate, signed-off decision.
- **Speed targets were missed in places.** They are recorded in
  [docs/reference/benchmarks.md](docs/reference/benchmarks.md).

The complete list is in [docs/concepts/limitations.md](docs/concepts/limitations.md).

## Try it

You need [uv](https://docs.astral.sh/uv/), a Python package manager.

```bash
uv sync                                                   # install everything
uv run python -m scripts.shd init --run projects/hospital_system/run.yaml
uv run python -m scripts.shd advance --run projects/hospital_system/run.yaml --through yesterday
uv run python -m scripts.shd status --run projects/hospital_system/run.yaml
uv run python -m scripts.shd report --run projects/hospital_system/run.yaml
```

In order: set up the hospital, simulate every day up to yesterday, show where it stands,
and write the `HANDOFF.md` report. Use `projects/behavioral_telehealth/run.yaml` to run the
telehealth practice, or `projects/dental_outpatient/run.yaml` for the dental group. Scheduling
this to run daily, and storing results in the cloud, is covered in
[docs/guides/running-daily.md](docs/guides/running-daily.md).

---

# For developers

## Repository layout

```
synthetic-healthcare-data/
├── common/                     # organization-agnostic engine
│   ├── engine/                 #   the day loop, saved state, ground truth, command runner
│   ├── simulation/             #   event calendar, keyed randomness, state machines, seasonality
│   ├── contract/               #   the delivery rules: batch layout, standard columns, hashing
│   ├── exporters/              #   batch writers (native format plus Parquet), manifests, storage
│   ├── defects/                #   the 13 deliberate-flaw types and the flaw ledger
│   ├── validation/             #   checks, reconciliation, leakage tests, consumer emulation
│   ├── schemas/                #   table and column definitions (the catalog)
│   ├── config/                 #   run settings models, assumption registry
│   ├── generators/             #   shared people generator, Synthea backstory fallback
│   ├── reference/              #   external data source registry
│   ├── docs/                   #   builds the data dictionaries and diagrams
│   └── utilities/              #   IDs and exact money (cents) helpers
├── projects/                   # one folder per simulated organization
│   ├── hospital_system/        #   catalog, run.yaml, config/, model/ (the daily rules)
│   ├── behavioral_telehealth/  #   catalog, run.yaml, config/, model/ (the daily rules)
│   └── dental_outpatient/      #   catalog, run.yaml, config/, model/ (the daily rules)
├── scripts/                    # shd.py (command-line tool), calibration, benchmarks
├── tests/                      # engine/, hospital/, telehealth/, fixtures/ (dental tests live in its project folder)
├── validation/                 # business-question SQL run against the delivered data
├── reference_data/             # external source registry, calibration inputs, manifests
├── docs/                       # guides and references, published as an MkDocs site
├── ops/                        # scheduler examples (GitHub Actions)
└── outputs/                    # generated landing, ground truth, defects, and state
```

## The delivery contract

- **Landing** ([docs/reference/landing-contract.md](docs/reference/landing-contract.md)): batches are
  partitioned by delivery date and closed by a control record written last, so a
  consumer can tell a finished batch from one still being written. Each table is an
  event, entity, snapshot, or reference table, delivered in its native format plus a
  Parquet copy.
- **Ground truth** mirrors landing without defects, and adds `latent/` (hidden
  variables such as no-show propensity, acuity, and length-of-stay draws) and
  `scenarios/`.
- **Defects** ([docs/concepts/defects.md](docs/concepts/defects.md)): 13 types, keyed by business key
  rather than file position. The manifest is always written, and every landing finding
  is reconciled to a manifest row.

## Determinism and idempotency

- All randomness is keyed (`RNGManager.keyed(name, *key)`), so checkpoints carry no RNG
  state and re-running a day reproduces identical content.
- Checkpoints preserve dict insertion order, so anything that depends on allocation order
  (for example weekly remits) replays identically. A regression test pins this.
- `shd rebuild --from D` restores the checkpoint for day D-1, re-runs, and asserts
  identical content hashes for batches that were already delivered.
- `shd advance --through <already-delivered>` is a no-op and exits 0.
- One-shot, per-day-subprocess, and `rebuild` runs are proven byte-identical by
  `tests/engine/test_determinism.py`.

## Provenance

Behavioral parameters are documented per setting in
`projects/<project>/config/assumptions.yaml` (units, meaning, tag, rationale) and
summarized in `docs/assumptions/`. No parameter is empirically calibrated yet. The
source registry records every planned source as not retrieved, and the bands in
`docs/concepts/calibration.md` are model-measured and tagged hypothetical. The owner can close
this gap by accepting the HCUP data use agreement and importing Census and BLS
summaries; the `scripts/reference/` hooks are prepared.

## Testing

```bash
uv run pytest -q -m "not slow"   # fast suite, about 2 minutes
uv run pytest -m slow -q         # full-scale bands, sweeps, 365-day runs
uv run ruff check . && uv run ruff format --check .
uv run mypy                      # strict on common/engine, common/contract, kernel
```

## Docker

```bash
docker build -t shd .
docker run --rm -v $PWD/outputs:/app/outputs \
  shd advance --run projects/hospital_system/run.yaml --through yesterday
```

## Documentation site

The `docs/` tree is an MkDocs Material site:

```bash
uv run --extra docs mkdocs serve   # preview at localhost:8000
```

The site rebuilds and deploys itself on every push to `main` that touches `docs/` or
`mkdocs.yml` (`.github/workflows/docs.yml`). The full runbook is in [docs/guides/running-daily.md](docs/guides/running-daily.md). For how the engine is
built, start with [docs/concepts/how-it-works.md](docs/concepts/how-it-works.md).
