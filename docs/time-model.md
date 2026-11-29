# Time model

ADR-005 in full, with the DST, midnight and late-data behaviors the engine
actually exercises.

## Storage

- Every exported timestamp is `Datetime("us", UTC)`. In CSV and NDJSON it is
  ISO-8601 with a `Z` suffix (`2025-12-01T05:00:00.000000Z`).
- Business-local dates are `Date` columns (`shift_date`, `effective_date`).
- Local zone context is an explicit column where meaningful:
  `facility.timezone`, `appointment.patient_timezone`,
  `appointment.provider_timezone`.

## Timestamp roles

Every timestamp field in the catalog declares one `ts_role`:

| `ts_role` | Meaning | Leakage rule (§9.4) |
|---|---|---|
| `occurred` | when it actually happened | ≤ batch cutoff |
| `recorded` | when the source wrote it | ≥ `occurred`, ≤ cutoff |
| `scheduled` / `planned` | future plan known at publish | may be future; publication itself ≤ cutoff |
| `effective_start` / `effective_end` | validity interval | any |
| `source_created` / `source_updated` | record bookkeeping | ≤ cutoff |
| `extracted` | `_extracted_at` | = the delivery's extraction instant |

## Business day and extraction

Business day D is `[D 00:00, D+1 00:00)` in the project's `home_timezone`
(hospital: facility zone; telehealth: America/New_York for batch
boundaries). The batch for D has `_extracted_at` = D+1 at 02:00 local.

## DST and midnight

All durations are computed in UTC microseconds. Tests cover both DST
transitions per project (spring-forward and fall-back day lengths: 23h and
25h). Shifts spanning midnight keep `shift_date` = the local start date.
Night-shift completions at 07:00 post in the *next* day's batch so their
`recorded_at` never violates the cutoff.

## Late data

`late_arriving` defects deliver a row up to 7 days after its window with
its original timestamps intact; `delayed_event` pushes `recorded_at` into a
later window (the row re-buckets). Both are reconciled to the defect
manifest. The consumer's incremental lookback must therefore be ≥ 8 days.
