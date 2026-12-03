# Dates, times, and time zones

Time handling is where many data pipelines quietly go wrong. This page explains the
rules this project follows so you know what to expect in the files.

## How times are stored

- Every timestamp is stored in **UTC**, the world reference clock. In CSV and NDJSON
  files it is written in ISO-8601 form with a `Z` on the end, for example
  `2025-12-01T05:00:00.000000Z`.
- Plain calendar dates, such as a shift's date or a license's effective date, are stored
  as dates with no time. They mean the *local* calendar day.
- When the local time zone matters, it is its own column, for example `facility.timezone`,
  `appointment.patient_timezone`, and `appointment.provider_timezone`.

## What each timestamp means

Many tables have more than one timestamp, and they mean different things. Every
timestamp field is labeled with a **role**, shown in the data dictionary.

| Role | Meaning | A rule it follows |
|---|---|---|
| `occurred` | When it actually happened | Never later than the end of the batch that contains it |
| `recorded` | When the source system wrote it down | Never earlier than `occurred`, and never later than the end of the batch |
| `scheduled` / `planned` | A future plan that was already known when it was published | May be in the future, but it must have been published before the batch ended |
| `effective_start` / `effective_end` | The period something is valid, such as a license or an insurance contract | Any dates |
| `source_created` / `source_updated` | The source system's own bookkeeping | Never later than the end of the batch |
| `extracted` | When the delivery was extracted (`_extracted_at`) | Equal to the delivery's extraction time |

The gap between `occurred` and `recorded` is intentional. Real systems write things down
a little after they happen, and some write them down much later.

## The business day

A "day" is midnight to midnight in the project's home time zone (the hospital and the dental group use
America/Chicago, and telehealth uses America/New_York for batch boundaries). The batch for
that day is extracted at 02:00 local time the next morning.

## Daylight saving time and midnight

- All durations are measured in UTC, so a shift is the right length even on the two days
  a year when the clocks change. Those days are 23 and 25 hours long, and the tests check
  both for each project.
- A shift that runs past midnight keeps the date it *started* on.
- A night shift that ends at 07:00 is recorded in the *next* day's batch, so its
  `recorded_at` never falls after the end of its own batch.

## Late data

Two of the [deliberate flaws](defects.md) move records in time:

- **Late arriving** rows are delivered up to 7 days after their window, with their
  original timestamps intact.
- **Delayed events** have their `recorded_at` pushed into a later window, so the row
  moves to a later batch.

Both are listed in the flaw ledger. If you load incrementally, look back at least 8 days
(see [Reading the delivered files](../reference/landing-contract.md)).
