# What you get

Each project writes everything under `outputs/<project>/`. Expect about 1.5 GB per project
for a full history. The folder is ignored by git, so it stays on your machine.

```
outputs/<project>/
├── landing/        the "source material": the files a data team would receive and load
├── ground_truth/   the same tables with no flaws, kept as the answer key
├── defects/        a ledger of every flaw that was added to landing/
├── state/          saved checkpoints so the next run picks up where this one stopped
├── manifests/      run records: seed, settings fingerprint, row counts, checksums
├── validation/     results of the checks, when you run them
└── HANDOFF.md      a plain report of what the data can and cannot answer
```

Only `landing/` is meant to be loaded. `ground_truth/` and `defects/` are for checking
your work afterwards. `state/` and `manifests/` belong to the generator.

## The source material: `landing/`

`landing/` imitates a nightly feed from an organization's software. It is split four levels
deep: **source system**, then **table**, then **day**, then **files**.

```
landing/
├── pms_system/                          one folder per source system
│   ├── appointment/                     one folder per table
│   │   ├── batch_date=2026-11-29/       one folder per day of delivery
│   │   └── batch_date=2026-11-30/
│   │       ├── part-DO_20261130-d1.csv      the system's own format
│   │       └── part-DO_20261130-d1.parquet  the same rows, as Parquet
│   └── patient/ …
├── revenue_system/ …
└── _control/batches/DO_20261130-d1.json     "this day is complete" record
```

- **Source systems** are the separate programs a real organization runs. A dental group has
  a practice-management system, a billing system, a revenue system, and so on. Each
  writes its own tables, just as in real life.
- **Each day folder holds what was written that day, not what happened that day.** A
  late record, or an appointment booked in January for March, sits in the folder for the
  day it was written. Use the dates inside the rows for business questions, not the
  folder name.
- **The control record** in `_control/batches/` is written last. A day is complete only
  when its control record exists, and the record lists every file with a checksum.
- **Every row carries a few delivery columns:** `_batch_id` (which day's delivery),
  `_delivery_seq` (above 1 means a re-send), and `_extracted_at` (when it was exported).
  Rows that describe a changing record also carry `_op` (insert, update, or delete) and
  `source_created_at` / `source_updated_at`. Rows that describe an event carry `occurred_at`
  (when it happened) and `recorded_at` (when the system wrote it down).
- **Times are in UTC.** Plain dates use the organization's local time zone.

## Why every file comes twice

Each table-day is written in the source system's own format, usually CSV for lists of
records and newline-delimited JSON for event streams, **and** as a Parquet copy with the
same rows. The control record shows both copies have identical content.

- **The native file is the realistic one.** Real systems hand over CSV and JSON exports,
  with everything those formats bring: every value is text, dates must be parsed, and
  types must be guessed. Practising on them is part of the point.
- **The Parquet copy is the convenient one.** It keeps column types, is much smaller, and
  every common tool reads it, so you can start modelling without writing a parser first.

Use whichever matches what you want to practise. If you only want to model, load the
Parquet.

## Four kinds of table

Every table is delivered in one of four ways, and each kind is loaded differently. The
data dictionaries, under **Reference** in the sidebar, say which kind each table is.

| Kind | What it holds | What each day's file contains |
|---|---|---|
| **Event** | Things that happened: a payment, a status change, a visit | Only the new events written that day |
| **Entity** | Records that change over time: a patient, an appointment, a claim | A full copy of every record that changed that day |
| **Snapshot** | Periodic pictures: a provider roster, a capacity count | A full picture on day 0 and every week, plus any change on the day it happens |
| **Reference** | Stable lists: procedure codes, payers, regions | Everything on day 0, then a full copy only when something changes |

## Next

Load it into a pipeline with [Data ingestion](../guides/loading-the-data.md).
