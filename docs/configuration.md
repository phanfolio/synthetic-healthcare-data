# Configuration reference

Two layers per project (ADR-011): the **run config** pins the run identity;
the **model config** pins behavior. `config/calibrated.yaml` overlays the
model config (deep merge) with script-derived values.

## Run config (`projects/<p>/run.yaml`)

```yaml
project: hospital_system
seed: 42
model_config: projects/hospital_system/config/default.yaml
simulation:
  start_date: 2024-12-01        # D-3; init creates state at start_date - 1
  home_timezone: America/Chicago
  warmup_days: 0
extract:
  cutoff_local: "02:00"          # _extracted_at = D+1 at this local time
  snapshot_weekday: 6           # Sunday snapshot cadence
  formats: [native, parquet]     # parquet twin always alongside native
output:
  root: outputs                  # local path or fsspec URL (D-7)
checkpoint:
  every_days: 1
  retain_daily: 14
  retain_month_end: true
defects:
  enabled: true
  rates: {duplicate: 0.005, missing: 0.01, ...}   # §5.6.1 per-entity types
  variant_maps: {column: {value: [variants]}}       # inconsistent_category
  schema_drift: [{entity, change, column, from_batch}]
  partial_batch_rate: 0.01
  replay_rate: 0.005
scenarios:                      # §6.H.3 / §6.T.3 kinds; unknown kinds raise
  - {name: winter_surge, kind: seasonal_surge, start: 2025-01-06,
     end: 2025-02-14, magnitude: 0.15, targets: {facility: FAC_00000001}}
batch_prefix: HS                 # <PROJ>_<YYYYMMDD> batch ids
```

Exit-code and guard semantics: `advance` refuses to resume when
`config_hash`, `catalog_hash` or `engine_version` differ (exit 2) unless
`--allow-config-change`, which records the override in
`landing/_control/config_changes.ndjson`. Scenario overlays with
`start > through_day` are allowed without the flag.

## Model config

`projects/hospital_system/config/default.yaml`: org layout (facilities,
departments, beds), calendar factors, ED (arrival rates by facility, ESI
mix, admit probabilities, LWBS/diversion), inpatient (LOS by unit, overflow
threshold, ICU transfer share, disposition mix, readmission hazards),
barriers (by disposition + resolution-hour distributions), workforce
(patients-per-RN, staffing ratio of beds, callouts, overtime caps, agency),
EVS cleaning minutes, electives (bookings/day, lead days, rebook window),
charges and budgets.

`projects/behavioral_telehealth/config/engine.yaml`: states, provider pool
(count, weekly caps, panel cap), demand (per-state referrals, panel size,
monthly/weekday factors), intake step abandonment, eligibility error rate,
scheduling (rolling horizon, request timeout), attendance (cancel,
re-engage), outreach failure, fees, follow-up cadences.

Every leaf of both files has an entry in the sibling
`assumptions.yaml` (units, meaning, tag, provenance, rationale) — enforced
by test. Tags: `empirical|derived` require a registry `source_id`;
everything else is `simplified`/`hypothetical` with `TODO(calibrate)`.
