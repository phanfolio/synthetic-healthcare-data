# Operations runbook

Everything the downstream hand-off needs, per PLAN §11. The generator stays
independent of the downstream stack (SPEC §29): these are the commands any
scheduler (cron, GitHub Actions, Dagster) runs.

## Daily job

```bash
uv run python -m scripts.shd advance --run projects/behavioral_telehealth/run.yaml --through yesterday
uv run python -m scripts.shd validate --run projects/behavioral_telehealth/run.yaml --batch yesterday
uv run python -m scripts.shd report --run projects/behavioral_telehealth/run.yaml

uv run python -m scripts.shd advance --run projects/hospital_system/run.yaml --through yesterday
uv run python -m scripts.shd validate --run projects/hospital_system/run.yaml --batch yesterday
uv run python -m scripts.shd report --run projects/hospital_system/run.yaml
```

- **Catch-up loop.** Missed runs self-heal: `--through yesterday` processes
  every missing day in order, one batch per day.
- **Idempotency.** Re-running a completed day is a no-op. `rebuild --from D`
  re-emits identical content for re-delivery (asserted by content hash).
- **Concurrency.** One writer per project: serialize runs (a scheduler
  concurrency group of 1).

## Exit codes (advance)

- `0` ok (including no-op)
- `2` config mismatch (checkpoint identity differs; `--allow-config-change`
  overrides and records the change in `landing/_control/config_changes.ndjson`)
- `3` validation error in ground truth

## Ephemeral CI runners

Sync `outputs/<project>/state/` down before `advance` and up after. State is
a directory of Parquet + JSON (no pickle, no RNG state); any object store
works. Keep one writer.

## Storage separation (with an S3 sink, D-7)

| Prefix | Readers |
|---|---|
| `s3://<bucket>/landing/<project>/…` | dlt / Databricks ingestion only |
| `s3://<bucket-truth>/<project>/{ground_truth,latent,defects}` | validation jobs only; no grant to ingestion or BI roles |
| `s3://<bucket-state>/<project>/state/` | the generator only |

Local runs write the same layout under `outputs/<project>/` by default;
`output.root` accepts any `fsspec` URL with the `s3` extra
(`uv sync --extra s3`).

## Suggested cadence

- Daily: `advance`, `validate --batch yesterday`, `report`.
- Weekly: `shd docs` regeneration check (`--check` fails when stale).
- Monthly: `rebuild --from <first of month>` as an idempotency audit.

## Hosting the docs (GitHub Pages)

The docs site is MkDocs Material (dependency group `docs`):

```bash
uv run --group docs mkdocs build --strict   # local check, site/ artifact
uv run --group docs mkdocs serve            # http://localhost:8000 preview
uv run --group docs mkdocs gh-deploy        # builds + pushes the gh-pages branch
```

After the first `gh-deploy`, enable Pages once in the GitHub UI: repo
**Settings → Pages → Deploy from a branch → `gh-pages` / root**. Later
deploys publish automatically. `site_url` in `mkdocs.yml` should be set
to the final URL (e.g. `https://phanfolio.github.io/synthetic-healthcare-data/`)
after the first deploy so absolute links and the sitemap resolve.
