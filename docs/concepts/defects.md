# Deliberate flaws

Real source systems are messy. Records get duplicated, fields are left blank, feeds arrive
late, and IDs do not always match across systems. Clean data would be a poor practice
ground, so this project adds flaws on purpose, which it calls **defects**.

The key promise: **every defect is logged**. The clean copy is always kept as ground
truth, and a ledger lists exactly what was changed. That lets you check whether your
pipeline found and fixed each problem.

## Defects versus real-world problems

It is important to separate two things.

**Real operational problems are part of the story, not defects.** A denied insurance
claim, a shortage of beds, a patient who leaves the ED without being seen, an admission
that is corrected later, or an appointment that gets rescheduled all really happened in the
simulation. They appear in the clean ground truth and are *never* in the defect ledger.

**Defects distort how the data is delivered**, not what happened. The clean copy stays
correct, and the delivered copy is the one that gets damaged. Defects never break the
simulation's own rules.

## The 13 kinds of defect

| Type | What it looks like |
|---|---|
| `duplicate` | An exact copy of a row in the same delivery |
| `missing` | A cell that should have a value is blank (never a primary key) |
| `inconsistent_category` | A category value is spelled differently, for example "ER" instead of "Emergency" |
| `inconsistent_date_format` | In CSV files, a date appears as `MM/DD/YYYY HH:MM` or `YYYYMMDD` |
| `delayed_event` | A record's `recorded_at` is pushed back by hours or days, so it lands in a later batch |
| `out_of_order` | An earlier step in a record's life is delivered *after* a later step, across batches |
| `late_arriving` | A record missed extraction and is re-delivered 1 to 7 days later, with its original timestamps |
| `id_mismatch` | An ID has a different format in another table (such as `tpat-123`, or zeros stripped), or points to nothing |
| `retroactive_correction` | The first delivery is wrong, and a later update row corrects it |
| `historical_attribute_change` | A snapshot shows an attribute changed with an effective time in the past |
| `schema_drift` | A table gains, renames, or widens a column from a given batch on, and `schema_version` increases |
| `partial_batch_failure` | A delivery is missing some tables, and they are re-delivered later |
| `replayed_batch` | A previous delivery's files are re-sent byte for byte under a new date |

How often each kind occurs is set in the run file. See [Configuring a run](../reference/configuration.md).

## The defect ledger

For every batch, the generator writes `defects/batch_date=D/defect_manifest.parquet`. It
is **always written**, even when no defects were added.

Each row identifies the affected record by its **business key** (`pk_value`), for example
the encounter id, and never by its position in a file. That means the ledger still makes
sense if rows are re-sorted or loaded in a different order.

## How the ledger is used

- **To check your pipeline.** Compare what your cleaning logic found with the ledger. Did
  it catch every duplicate? Did it fix the date formats?
- **To check the generator.** Our own validation compares every problem found in the
  delivered data with the ledger. A problem that is *not* in the ledger means a bug in the
  generator, not a defect. See [How the data is checked](validation.md).
- **To compare with the truth.** With defects turned on, a clean rebuild of the delivered
  data may differ from `shd truth` only on rows and cells the ledger lists.
