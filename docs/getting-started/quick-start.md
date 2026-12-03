# Quick start

The short path from a fresh checkout to generated data. Each step links to the details.

## Once

1. **Tooling.** Install [uv](https://docs.astral.sh/uv/), then run `uv sync` in the repo root
   ([Setup](setup.md)).
2. **Pick a project.** Each organization has a run file: `projects/hospital_system/run.yaml`
   `projects/behavioral_telehealth/run.yaml`, or `projects/dental_outpatient/run.yaml`. The
   examples below use the hospital.

## Generate data

```bash
# 1. Set up the hospital and write the day-0 batch
uv run python -m scripts.shd init --run projects/hospital_system/run.yaml

# 2. Simulate every day up to yesterday
uv run python -m scripts.shd advance --run projects/hospital_system/run.yaml --through yesterday

# 3. See where it stands
uv run python -m scripts.shd status --run projects/hospital_system/run.yaml

# 4. Write a plain report of what the data can and cannot answer
uv run python -m scripts.shd report --run projects/hospital_system/run.yaml
```

!!! note "The first run takes a while"
    The first `advance` catches up from the run file's start date, so it simulates every
    day since then. The delivered hospital data (24 months) took about 37 minutes, and the
    telehealth data took roughly 23 minutes of computing time. After that, each new day takes
    a few seconds. See [Benchmarks](../reference/benchmarks.md).

## What you get

Everything lands under `outputs/<project>/`:

```
landing/        the delivered batches, one folder per day (what a data team ingests)
ground_truth/   the clean answers, plus hidden traits such as no-show tendency
defects/        the ledger of every flaw that was added
state/          saved checkpoints, so the next day starts where the last one ended
manifests/      run records: seed, settings fingerprint, counts, and checksums
validation/     results of the checks
HANDOFF.md      a plain report of what the data can and cannot be used to answer
```

## Take a first look

[DuckDB](../reference/glossary.md) can query the delivered files directly. For example, to see
ten hospital admit, discharge, and transfer events:

```sql
select *
from read_parquet('outputs/hospital_system/landing/adt_system/adt_event/batch_date=*/*.parquet')
limit 10;
```

The landing data contains the deliberate flaws, so a few rows will be duplicates, blanks, or
late arrivals, just as a real feed would. To see the clean version of any table as of a given
day, use `truth`:

```bash
uv run python -m scripts.shd truth --run projects/hospital_system/run.yaml --as-of 2025-06-30 --entity encounter
```

## Check it works

```bash
uv run pytest -q -m "not slow"   # fast suite, about 2 minutes
```

## Where to next

- **How does it work?** Read [How it works](../concepts/how-it-works.md).
- **Loading the files into a pipeline?** See [Loading the data](../guides/loading-the-data.md).
- **Changing the dates, seed, or flaw rates?** See [Configuration](../reference/configuration.md).
- **Running it on a schedule?** See [Running it every day](../guides/running-daily.md).
- **Something failed?** See [Troubleshooting](../guides/troubleshooting.md).
