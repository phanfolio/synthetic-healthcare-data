# Intentional data-quality defects

The full catalog is PLAN §5.6.1; the manifest schema is §5.6.3 (always
written, even empty). This page documents the distinction SPEC §19 requires.

## Natural vs injected

**Real operational problems are ground truth, not defects.** Legitimate
claim denials, capacity shortages, LWBS, ADT cancel/correction events
(A11/A13), appointment edits and patient moves are simulated reality: they
appear only in the business data, never in the defect manifest.

**Injected representation defects** distort the *delivered* representation
of ground truth and are always manifest-listed:

| Type | Scope |
|---|---|
| `duplicate` | exact copy in the same delivery |
| `cross_batch_duplicate` | copy re-delivered 1-3 days later |
| `missing` | defect-eligible, non-PK cell nulled |
| `inconsistent_category` | domain value re-spelled (per-field variant map) |
| `inconsistent_date_format` | CSV: `MM/DD/YYYY HH:MM` or `YYYYMMDD` |
| `delayed_event` | `recorded_at` pushed hours-days; the row re-buckets |
| `out_of_order` | cross-batch inversion: the earlier lifecycle row deferred |
| `late_arriving` | extraction miss re-delivered 1-7 days later, timestamps intact |
| `id_mismatch` | FK/PK format variance (`tpat-123`, zeros stripped) or orphan |
| `retroactive_correction` | wrong first delivery; later U row corrects |
| `historical_attribute_change` | snapshot attribute with a past effective time |
| `schema_drift` | scheduled add/rename/widen from a given batch; `schema_version` bumps |
| `partial_batch_failure` | entities missing from a delivery; redelivered as d2 |
| `replayed_batch` | prior delivery's files re-sent byte-identically under a new partition |

PKs are never nulled, and defects never violate ground-truth state machines.

## Manifest usage

`defects/batch_date=D/defect_manifest.parquet` keys every row by business
key (`pk_value`), never file position. Downstream validation reconciles
every landing finding to a manifest row; an unexplained finding is a
generation bug (SPEC §26). With defects on, consumer emulation may differ
from `shd truth` only on manifest-listed rows and cells.
