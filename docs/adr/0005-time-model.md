# ADR-0005: Time model (UTC storage, explicit local zones, business days)

Status: Accepted (PLAN §4, ADR-005).

## Decision

- **Storage.** Every exported timestamp is `Datetime("us", "UTC")`; CSV/NDJSON
  render ISO-8601 with `Z`.
- **Local context.** Business-local dates are `Date` columns; the local zone is
  an explicit column where meaningful (`facility.timezone`,
  `appointment.patient_timezone`, `appointment.provider_timezone`).
- **Business day** D is `[D 00:00, D+1 00:00)` in the project's
  `home_timezone`. Hospital home = facility zone; telehealth home =
  America/New_York for batch boundaries only.
- **Telehealth state zones:** NY and FL → America/New_York (panhandle Central
  time ignored); IL and TX → America/Chicago (El Paso ignored); CA →
  America/Los_Angeles. Provider templates are defined in the provider's home
  zone; patient preferences in the patient's zone; matching compares UTC instants.
- **Timestamp roles.** Every catalog timestamp declares one `ts_role`:
  `occurred`, `recorded`, `scheduled`/`planned`,
  `effective_start`/`effective_end`, `source_created`/`source_updated`,
  `extracted`. This drives validation, leakage tests and docs.
- **Extraction time.** The batch for D has `_extracted_at` = D+1 at
  `extract.cutoff_local` (default 02:00 local), converted to UTC.
- **DST and midnight.** Durations are computed in UTC microseconds; shifts
  spanning midnight keep `shift_date` = local start date; a test covers both
  DST transitions in every project.

## Consequence

DuckDB renders `TIMESTAMPTZ` in the session zone: validation queries start
with `SET TimeZone='UTC';` (display artifact only).
