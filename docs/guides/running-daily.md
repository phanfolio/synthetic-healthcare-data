# Running it every day

Once a project is built, a scheduled job can add one new day of data each morning. This page
covers the daily job, how to store results, and how to publish these docs.

The generator does not depend on any particular scheduler. These are plain commands that cron,
GitHub Actions, Dagster, or anything similar can run. An example GitHub Actions workflow is in
`ops/github-actions/daily-advance.yml`.

## The daily job

Run these three commands for each project:

```bash
uv run python -m scripts.shd advance  --run projects/hospital_system/run.yaml --through yesterday
uv run python -m scripts.shd validate --run projects/hospital_system/run.yaml --batch yesterday
uv run python -m scripts.shd report   --run projects/hospital_system/run.yaml
```

Use `projects/behavioral_telehealth/run.yaml` for the telehealth practice, or
`projects/dental_outpatient/run.yaml` for the dental group.

| What | How it behaves |
|---|---|
| **Missed days** | `--through yesterday` simulates every missing day in order, one batch per day, so a missed run fixes itself the next time |
| **Repeating a day** | Re-running a day that is already complete does nothing |
| **Taking turns** | Only one run may write to a project at a time. Set your scheduler to allow one run at once (a "concurrency group of 1") |
| **Exit codes** | `0` success, `2` settings changed, `3` the clean data failed its checks. See [CLI](../reference/cli.md#exit-codes-for-advance) |

A real day takes seconds: about 2.7 seconds for telehealth and about 5.2 seconds for the
hospital. See [Benchmarks](../reference/benchmarks.md).

## Suggested schedule

| How often | What to run |
|---|---|
| Daily | `advance`, `validate --batch yesterday`, and `report` |
| Weekly | `shd docs --check`, which fails if the data dictionaries are out of date |
| Monthly | `rebuild --from <first of the month>` as an audit that replays still match exactly |

## Temporary runners (CI)

Machines that disappear after each run, such as GitHub-hosted runners, lose their disk. Copy
`outputs/<project>/state/` down before `advance` and back up afterward. The saved state is just a folder of
Parquet and JSON files, so any object store will do. Remember to keep to one writer.

## Storing output in the cloud

Set `output.root` in the run file to a cloud address such as `s3://my-bucket/...`. This needs the
extra install `uv sync --extra s3`. See [Setup](../getting-started/setup.md#optional-extras).

If you do, consider keeping the three kinds of output apart, so each reader sees only what it needs:

| Location | Who should read it |
|---|---|
| `s3://<bucket>/landing/<project>/...` | Your ingestion tools only (dlt, Databricks, and so on) |
| `s3://<bucket-truth>/<project>/{ground_truth,latent,defects}` | Validation jobs only. Give ingestion and BI roles **no** access, because this is the answer key |
| `s3://<bucket-state>/<project>/state/` | The generator only |

Local runs write the same layout under `outputs/<project>/`.

## Publishing these docs

The documentation is a [MkDocs Material](https://squidfunnel.github.io/mkdocs-material/) site.
Install it with `uv sync --extra docs`, then:

```bash
uv run --extra docs mkdocs build --strict   # check locally; broken links fail the build
uv run --extra docs mkdocs serve            # preview at http://localhost:8000
```

You do not deploy by hand. A GitHub Actions workflow (`.github/workflows/docs.yml`) rebuilds the
site on every push to `main` that changes `docs/`, `mkdocs.yml`, or the dependency files, and
publishes it to GitHub Pages. On pull requests it only builds, so a broken link fails the check
before it reaches the live site.

Switch Pages to the workflow once: repository **Settings → Pages → Source: GitHub Actions**.
Make sure `site_url` in `mkdocs.yml` matches the final address so absolute links and the sitemap
resolve.

The data dictionaries, diagrams, and assumption lists are generated from the table definitions.
Rebuild them with `shd docs` after changing a definition.
