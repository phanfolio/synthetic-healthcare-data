# ADR-0004: Persisted state as tables (Parquet + JSON); no pickle

Status: Accepted (PLAN §4, ADR-004).

## Decision

`SimState = {tables: dict[str, pl.DataFrame], calendar: EventCalendar,
counters: dict[str, int], meta}`. State holds only what future processing
needs: open/in-flight entities; resource pools and queues;
published-but-unconsumed slots; per-entity rolling summaries; the defect
deferral queue; ID counters. Closed history lives in ground-truth batches.

## Checkpoint layout (`outputs/<project>/state/`)

```
state/
  CURRENT                       # text: last complete checkpoint day
  checkpoints/<YYYY-MM-DD>/
    meta.json                   # project, engine_version, schema_version,
                                # config_hash, seed, through_day, counters,
                                # catalog_hash, created_at
    calendar.parquet
    tables/<name>.parquet
    CHECKSUMS.json              # sha256 per file
```

## Rules

- Atomicity: write `checkpoints/.tmp-<day>/`, fsync, rename; update `CURRENT` last.
- Retention: last 14 daily checkpoints plus month-ends (configurable).
- Guards: `advance` refuses to resume when `config_hash`, `catalog_hash` or
  `engine_version` differ, unless `--allow-config-change`; an override records a
  `config_change` row in `landing/_control/`. Scenario overlays with
  `start > through_day` are allowed without the flag.

## Escape hatch

None for pickle: state tables must stay inspectable with DuckDB.
