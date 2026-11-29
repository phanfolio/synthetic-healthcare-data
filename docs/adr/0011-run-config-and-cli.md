# ADR-0011: One run configuration model and one CLI

Status: Accepted (PLAN §4, ADR-011).

## Decision

`projects/<p>/run.yaml` is loaded into `ProjectRunConfig` (model parameters
stay in `config/default.yaml`):

```yaml
project: hospital_system
seed: 42
model_config: projects/hospital_system/config/default.yaml
simulation: {start_date: 2024-12-01, home_timezone: America/Chicago, warmup_days: 60}
extract:   {cutoff_local: "02:00", snapshot_weekday: 6, formats: [native, parquet]}
output:    {root: outputs}
checkpoint:{every_days: 1, retain_daily: 14, retain_month_end: true}
defects:   {enabled: true, rates: {...}, schema_drift: [...], partial_batch_rate: 0.01, replay_rate: 0.005}
scenarios: [ {name: ..., kind: ..., start: ..., end: ..., magnitude: ..., targets: {...}} ]
```

One CLI, `scripts/shd.py` (`uv run python -m scripts.shd <command>`), with:
`init`, `advance --through`, `rebuild --from`, `validate`, `status`, `truth`,
`docs [--check]`, `report`, `bench`. Exit codes for `advance`: 0 ok,
2 config mismatch, 3 validation error in ground truth. `scripts/generate.py`
is deleted once `shd` reaches parity; `scripts/data_dictionary.py` folds into
`shd docs`.
