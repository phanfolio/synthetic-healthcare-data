# The landing contract — consumer guide

This is the binding contract for anything ingesting `outputs/<project>/landing/`
(dlt, Databricks, dbt). Layout, columns, classes and control semantics are
PLAN §5, restated as the downstream recipe.

## Layout

```
landing/<source_system>/<entity>/batch_date=YYYY-MM-DD/
    part-<batch_id>-d<delivery_seq>.<native>      # csv | ndjson | parquet
    part-<batch_id>-d<delivery_seq>.parquet        # twin, always
landing/_control/batches/<batch_id>-d<delivery_seq>.json
landing/_control/batch_log.ndjson                 # append-only mirror
landing/_control/config_changes.ndjson
```

- The batch for day D covers `[D 00:00, D+1 00:00)` in the project's home
  timezone; `_extracted_at` = D+1 at the local cutoff (02:00), in UTC.
- **Treat a delivery as present only when its control record exists.**
  Data files are written first; the control record is written last. A
  partition without a control record is a partial write in progress.

## Standard columns (per table class)

| Column | On | Meaning |
|---|---|---|
| `_batch_id` | all | `HS_20250314` / `BT_20250314` |
| `_delivery_seq` | all | 1 first delivery; ≥2 for redeliveries |
| `_extracted_at` | all | extraction instant (UTC) |
| `_op` | entity | I/U/D; row is the **full image** after the change |
| `source_created_at` / `source_updated_at` | entity, snapshot | record bookkeeping |
| `occurred_at` / `recorded_at` | event | truth time; write time (lag modeled) |

## Table classes and the downstream recipe

| Class | Delivered | dbt recipe |
|---|---|---|
| `event` | append-only rows, `recorded_at` in window | `incremental`, `unique_key=<entity>_id`, dedupe on `_batch_id, _delivery_seq` |
| `entity` | one row per change, `source_updated_at` in window | `incremental` merge on PK ordered by `source_updated_at, _extracted_at, _delivery_seq`; deletes via `_op='D'` |
| `snapshot` | full image weekly (snapshot weekday) + day 0 | `snapshot` (SCD2, check strategy); changes between snapshots are **not** delivered |
| `reference` | day 0, then only on change (full image) | seed-like full refresh |

**Incremental filter with lookback** (late arrivals up to 7 days):

```sql
where _extracted_at > (select max(_extracted_at) from {{ this }})
  - interval '8 days'
```

**Entity merge ordering**: `source_updated_at desc, _extracted_at desc,
_delivery_seq desc`.

**Replays**: `status=replay` control records re-send a prior delivery's
files byte-identically under a new `batch_date` partition. Skip them (they
are duplicates by contract).

**Partials**: `status=partial` lists `missing_entities`; the redelivery
arrives as `delivery_seq=2` 1-2 days later with `redelivers` pointing at
the original batch.

## Sample load (DuckDB)

```sql
SET TimeZone='UTC';  -- required first statement (display artifact only)

-- Events: latest delivery wins per PK.
create or replace table adt as
select * exclude (_rn, _batch_id, _delivery_seq)
from (
    select *, row_number() over (
        partition by adt_event_id
        order by _delivery_seq, _extracted_at
    ) as _rn
    from read_parquet('landing/adt_system/adt_event/batch_date=*/*.parquet')
) where _rn = 1 and status = 'complete';  -- join to control records in practice

-- Entities: latest image per PK.
create or replace table encounter as
select * from (
    select *, row_number() over (
        partition by encounter_id
        order by source_updated_at desc, _extracted_at desc, _delivery_seq desc
    ) as _rn
    from read_parquet('landing/ehr_system/encounter/batch_date=*/*.parquet')
) where _rn = 1 and _op != 'D';
```

**Freshness**: source freshness checks should use `_extracted_at`, not
event times — late-arriving and delayed rows legitimately carry older
`recorded_at`.

## Idempotency

Re-running a day reproduces byte-identical content (content hashes are
canonical row hashes, not file bytes). `shd rebuild --from D` proves it:
the runner restores the D-1 checkpoint, re-runs the days, and asserts every
delivered batch's content hash is unchanged.
