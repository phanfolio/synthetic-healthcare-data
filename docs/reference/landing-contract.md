# Landing contract

This page is the reference for anyone loading the generated data into a warehouse or pipeline.
The "landing contract" is the set of promises the generator makes about the delivered
files, so that your ingestion code can be written once and trusted.

Everything delivered lives in `outputs/<project>/landing/`.

## How the files are laid out

```
landing/<source_system>/<entity>/batch_date=YYYY-MM-DD/
    part-<batch_id>-d<delivery_seq>.<native>      # csv, ndjson, or parquet
    part-<batch_id>-d<delivery_seq>.parquet        # a Parquet copy, always
landing/_control/batches/<batch_id>-d<delivery_seq>.json
landing/_control/batch_log.ndjson                 # append-only mirror of the control records
landing/_control/config_changes.ndjson
```

In words: each **source system** (scheduling, billing, and so on) has a folder per
**entity** (table), and inside it one folder per **day**. Each day's files come in the
system's native format, plus a Parquet copy so you can always read them with the same
tools.

- A **batch** for day D covers midnight to midnight, local time, in the project's home
  time zone. It is extracted at 02:00 local time the next morning, so `_extracted_at`
  is D+1 at 02:00 (stored in UTC).
- The batch id looks like `HS_20250314` (hospital) or `BT_20250314` (telehealth).
- **Only trust a delivery once its control record exists.** The data files are written
  first and the control record is written last. A folder without a control record is a
  write in progress. Skip it and check again later.

## The extra columns on every row

Besides the business columns, every delivered row carries a few bookkeeping columns.

| Column | On which tables | What it means |
|---|---|---|
| `_batch_id` | all | Which batch delivered the row |
| `_delivery_seq` | all | `1` for the first delivery of a batch, `2` or more for re-deliveries |
| `_extracted_at` | all | When the row was extracted (UTC) |
| `_op` | entity tables | `I` insert, `U` update, `D` delete. The row is the **full image** after the change |
| `source_created_at`, `source_updated_at` | entity and snapshot tables | When the source system created and last changed the record |
| `occurred_at`, `recorded_at` | event tables | When the event really happened, and when the system wrote it down (there is a realistic lag) |

## The four kinds of table

Every table is delivered in one of four ways, and each has a recommended way to load it.
The "dbt recipe" column is for teams using [dbt](glossary.md), a SQL transformation tool.

| Kind | What is delivered | How to load it |
|---|---|---|
| **Event** (something that happened, such as a bed assignment) | New rows only, in the batch whose window contains `recorded_at` | Append. Remove repeats by key, keeping the latest delivery. In dbt: `incremental`, `unique_key=<entity>_id`, dedupe on `_batch_id, _delivery_seq` |
| **Entity** (a thing that changes, such as an encounter) | One row each time the thing changes, whose `source_updated_at` falls in the window | Keep the latest image of each key, ordered by `source_updated_at`, `_extracted_at`, `_delivery_seq`. A row with `_op = 'D'` means delete. In dbt: `incremental` merge on the primary key |
| **Snapshot** (a periodic picture, such as capacity) | The engine re-sends the full current image of every row on day 0 and on each `extract.snapshot_weekday`; rows keep their original `source_created_at` / `source_updated_at`, and one row per key appears in that batch. Master-list tables (facilities, providers, and the like) work this way. Any change the model emits on other days is delivered as an extra row that day. Exception: `periodic_row` tables, where the model itself emits one new row per period (such as a weekly measurement), are never re-sent | Treat as a slowly changing history. In dbt: `snapshot` with the check strategy |
| **Reference** (a stable list, such as departments) | Everything on day 0, then only when something changes (a full image each time) | A simple full refresh |

### Allow for late data

Some records arrive late on purpose (see [Deliberate flaws](../concepts/defects.md)), up to 7 days
after they should have. If you load incrementally, look back far enough to catch them:

```sql
where _extracted_at > (select max(_extracted_at) from {{ this }})
  - interval '8 days'
```

### Re-sent days (replays)

A control record with `status=replay` means a previous delivery's files were re-sent
byte for byte under a new `batch_date` folder. These are duplicates by definition, so
skip them.

### Incomplete days (partials)

A control record with `status=partial` lists `missing_entities`: tables that were left
out of that delivery. The missing tables are re-delivered 1 to 2 days later as
`delivery_seq=2`, and the control record's `redelivers` field points back at the
original batch.

## Loading recipes

Worked examples in DuckDB and dbt, and advice on freshness checks, are in
[Loading the data](../guides/loading-the-data.md).

## Safe to re-run

Re-running a day reproduces the same content. The check compares each row's canonical
content hash (a fingerprint of the values), not the file bytes. The command
`shd rebuild --from D` proves it: it restores the saved state from the day before D,
re-runs the days, and confirms every delivered batch has an unchanged fingerprint.
