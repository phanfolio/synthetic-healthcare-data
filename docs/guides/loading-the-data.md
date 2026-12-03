# Loading the data

How to load the delivered files into a warehouse or query them locally. The full set of rules
is in the [Landing contract](../reference/landing-contract.md). This page is the practical recipe.

## The recipe in five steps

1. **Wait for the control record.** Only read a batch once its control file exists in
   `landing/_control/batches/`. A folder without one is a write in progress.
2. **Skip replays.** A control record with `status=replay` means the files are a byte-for-byte
   re-send of an earlier delivery.
3. **Load each table by its kind.** Events are appended, entities keep the latest image of each
   key, snapshots are a history, and reference tables are refreshed in full.
4. **Remove repeats.** Some rows are duplicates on purpose. Keep one row per key.
5. **Look back eight days.** Some records arrive up to 7 days late.

## Example: DuckDB

[DuckDB](../reference/glossary.md) can query the files in place. This loads one event table and
one entity table.

```sql
SET TimeZone='UTC';  -- run this first; otherwise timestamps just display in your local zone

-- Events: the earliest complete delivery of each row wins.
create or replace table adt as
select * exclude (_rn, _batch_id, _delivery_seq)
from (
    select *, row_number() over (
        partition by adt_event_id
        order by _delivery_seq, _extracted_at
    ) as _rn
    from read_parquet('landing/adt_system/adt_event/batch_date=*/*.parquet')
) where _rn = 1 and status = 'complete';  -- join to the control records in practice

-- Entities: the latest image of each record wins, and deleted rows are dropped.
create or replace table encounter as
select * from (
    select *, row_number() over (
        partition by encounter_id
        order by source_updated_at desc, _extracted_at desc, _delivery_seq desc
    ) as _rn
    from read_parquet('landing/ehr_system/encounter/batch_date=*/*.parquet')
) where _rn = 1 and _op != 'D';
```

## Example: dbt incremental load

If your event data is loaded incrementally, filter with a lookback so late arrivals are caught:

```sql
where _extracted_at > (select max(_extracted_at) from {{ this }})
  - interval '8 days'
```

See the [Landing contract](../reference/landing-contract.md#the-four-kinds-of-table) for the
recommended dbt strategy for each kind of table.

## Check your result

Because the clean answer is kept, you can test your pipeline. With the flaws turned off, your loaded
tables should match `shd truth` exactly. With flaws on, they may differ only on rows the
[flaw ledger](../concepts/defects.md#the-defect-ledger) lists. That is how this project checks
its own reference loader, described in [How the data is checked](../concepts/validation.md).

## Money columns

In the hospital and telehealth projects, every money amount comes in two columns: dollars as a
decimal number (for example `total_charge`), and the same amount in whole cents (for example
`total_charge_cents`). Add up, compare, and reconcile the cents columns. Adding decimal dollars
drifts by fractions of a cent, and whole cents never do.

When a total is made of parts, such as a payment made of several lines, its cents value is the
exact sum of the parts' cents. That can be one cent away from rounding the dollar total. The dental
project stores cents only. The dollar columns stay for now, so existing loaders keep working, and
will be removed in a future version.

## Monitor freshness with `_extracted_at`

If you alert on stale data, use `_extracted_at`, not event times. Late and delayed rows legitimately carry
older `recorded_at` values, so event times would make a healthy feed look stale.
