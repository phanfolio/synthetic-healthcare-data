# Configuring a run

Each project is controlled by two files:

- The **run file** (`projects/<project>/run.yaml`) says *what run this is*: the seed, the start
  date, the output location, how messy the data should be, and which stress scenarios to apply.
- The **model settings** (`projects/<project>/config/`) say *how the organization behaves*:
  how many beds there are, how often people miss appointments, and so on.

A third file, `config/calibrated.yaml`, holds values found by the calibration scripts. It is
layered over the model settings, and its values win.

## The run file

Here is an annotated example (the hospital's), with plain-language comments.

```yaml
project: hospital_system
seed: 42                         # same seed = same data
model_config: projects/hospital_system/config/default.yaml
simulation:
  start_date: 2024-12-01         # the first simulated day; init creates the world the day before
  home_timezone: America/Chicago # decides where "midnight" falls for each daily batch
  warmup_days: 0                 # days to simulate before data starts being delivered
extract:
  cutoff_local: "02:00"          # each day's batch is extracted at this local time the next morning
  snapshot_weekday: 6            # which weekday weekly snapshots are taken (6 = Sunday)
  formats: [native, parquet]     # a Parquet copy is always written alongside the native format
output:
  root: outputs                  # a local folder, or a cloud address such as s3://...
checkpoint:
  every_days: 1                  # save the world at the end of every day
  retain_daily: 14               # keep the last 14 daily checkpoints
  retain_month_end: true         # and keep the one from the end of each month
defects:
  enabled: true                  # turn the deliberate flaws on or off
  rates: {duplicate: 0.005, missing: 0.01, ...}   # how often each kind of flaw happens
  variant_maps: {column: {value: [variants]}}     # alternate spellings for "inconsistent category"
  schema_drift: [{entity, change, column, from_batch}]   # planned column changes
  partial_batch_failure_rate: 0.01   # share of days with a table missing  (key: partial_batch_rate)
  replay_rate: 0.005             # share of days that are sent again
scenarios:                       # stress events; an unknown kind is an error, not ignored
  - {name: winter_surge, kind: seasonal_surge, start: 2025-01-06,
     end: 2025-02-14, magnitude: 0.15, targets: {facility: FAC_00000001}}
batch_prefix: HS                 # batch ids look like HS_20250314
```

!!! tip "Turn flaws off for a clean feed"
    Set `defects.enabled: false` to get delivered data with no deliberate flaws. The
    flaw ledger is still written, and it will be empty.

### Scenarios

A **scenario** is a planned stress event, such as a winter surge in emergency visits or a
set of beds closed for maintenance. Each has a name, a kind, a start and end date, a
magnitude, and a target (for example one facility). Scenarios are saved with the ground
truth, so you can tell afterwards exactly when and where stress was applied.

A scenario that starts after the day you are advancing to is allowed without any warning,
so you can announce a future event in advance (the delivered hospital data does this with a
bed closure announced 21 days ahead).

### Protection against accidental changes

If you change the run settings partway through, resuming could quietly mix two different
simulations. To prevent this, `advance` refuses to continue (exit code 2) when the settings
fingerprint, the table-definition fingerprint, or the engine version differs from the saved
state. Pass `--allow-config-change` to override. The override is recorded in
`landing/_control/config_changes.ndjson`.

## The model settings

**Hospital** (`config/default.yaml`) controls:

- the layout: facilities, departments, and beds
- calendar factors, such as busier winters
- the emergency department: arrivals by facility, severity mix, admission probabilities,
  leaving-without-being-seen, and diversion
- inpatient care: length of stay by unit, the overflow threshold, ICU transfers, where
  patients go after discharge, and readmission risk
- discharge barriers, and how long they take to resolve
- workforce: patients per nurse, how many beds are staffed, callouts, overtime limits, and agency use
- cleaning times, elective surgery bookings, charges, and budgets

**Telehealth** (`config/engine.yaml`) controls:

- the states served
- the provider pool: count, weekly visit caps, and panel caps
- demand: referrals per state, patient panel size, and monthly and weekday patterns
- how many people drop out at each intake step, and how often eligibility checks fail
- scheduling: the rolling window of published slots, and when requests time out
- attendance: cancellations and re-engagement
- outreach failures, fees, and follow-up schedules

## Where each number comes from

Every setting has an entry in the sibling `assumptions.yaml` with its units, its meaning, a
**tag**, where it came from, and the reasoning behind it. A test enforces that no setting is
missing. The tags are:

| Tag | Meaning |
|---|---|
| `empirical` | Taken directly from public reference data. Needs a registered source |
| `derived` | Fit from reference data. Needs a registered source |
| `simplified` | A deliberate simplification of reality |
| `hypothetical` | An invented business rule or an educated guess |
| `stress` | Part of a deliberately injected scenario |

At the moment **no setting is tagged `empirical`**. See [What it is and is not](../concepts/limitations.md).
The full lists are in the assumption pages in the sidebar.
