# Quick start

The short path from a fresh checkout to generated data. Each step links to the details.

## Once

1. **Tooling.** Install [uv](https://docs.astral.sh/uv/), then run `uv sync` in the repo root
   ([Setup](setup.md)).
2. **Pick a project.** Each organization has a run file: `projects/hospital_system/run.yaml`,
   `projects/behavioral_telehealth/run.yaml`, or `projects/dental_outpatient/run.yaml`. The
   examples below use the dental group.

## Generate data

```bash
# 1. Create day 0: the organization as it stands before the history starts
uv run python -m scripts.shd init --run projects/dental_outpatient/run.yaml

# 2. Simulate every day up to the date given, printing one line per day
uv run python -m scripts.shd advance --run projects/dental_outpatient/run.yaml --through 2026-11-30

# 3. Check every delivered day
uv run python -m scripts.shd validate --run projects/dental_outpatient/run.yaml --full

# 4. Write a plain report of what the data can and cannot answer
uv run python -m scripts.shd report --run projects/dental_outpatient/run.yaml
```

Use `--through yesterday` instead of a date to keep a project running like a live daily
feed. The same run file and seed always produce identical files, so you only need to
generate once.

!!! note "The first run takes a while"
    The first `advance` simulates every day since the run file's start date. A full history
    takes from a few minutes to about 40 minutes, depending on the project. After that, each
    new day takes a few seconds. See [Benchmarks](../reference/benchmarks.md).

To see the clean version of any table as of a given day, use `truth`:

```bash
uv run python -m scripts.shd truth --run projects/dental_outpatient/run.yaml --as-of 2026-06-30 --entity appointment
```

## Where to next

- **What did it write?** See [What you get](output.md).
- **Loading the files into a pipeline?** See [Data ingestion](../guides/loading-the-data.md).
- **How does it work?** Read [How it works](../concepts/how-it-works.md).
- **Changing the dates, seed, or flaw rates?** See [Configuration](../reference/configuration.md).
- **Running it on a schedule?** See [Running it every day](../guides/running-daily.md).
- **Something failed?** See [Troubleshooting](../guides/troubleshooting.md).
