# Execution plan: live-forward simulation engine, daily incremental feeds, and spec completion

| | |
|---|---|
| Repository | `_tools/synthetic-healthcare-data` |
| Written | 2026-11-28 |
| Audience | The coding agent that will **execute** this plan end to end |
| Requirements source | [`original-project-spec.md`](original-project-spec.md), cited as `SPEC §N` |
| Inputs folded in | Architecture review of 2026-11-28 (findings `F-*`) and the follow-up verification review `claude-followup-verification-review.md` (findings `N-*`, `CO-*`) |
| Decision already made | Build the **live-forward, day-stepped engine** ("option B") directly. No drip-feed intermediate. The service is not live, so there is no backward-compatibility constraint on schemas, file layout, IDs, or APIs. |

---

## 0. How to use this document

### 0.1 Reading order

1. §1–§3: what exists, what's wrong, and the decisions you must not reopen.
2. §4 (ADRs) and §5 (contracts): the binding technical design. Implement exactly these interfaces unless an ADR's "Escape hatch" applies.
3. §6–§7: target datasets and behavior models for each project.
4. §8: milestones and work items, in dependency order. **This is your task list.**
5. §9–§12: verification, documentation, operations, definition of done.

### 0.2 Operating rules for the executing agent (mandatory)

These come from the project owner's standing instructions.

1. **No git operations that publish or record.** Do not commit, push, tag, or create or merge PRs. Do not add yourself as a co-author or contributor in commits, PRs, code comments, or docs. The owner handles git.
2. **Report exact commands and results.** At the end of every milestone, append to `docs/plans/execution-log.md`:
   - the commands run (`uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, benchmarks, CLI runs);
   - their verbatim summary lines;
   - each acceptance criterion with pass, fail, or deferred, and the evidence.
3. **Never fabricate provenance.** A parameter is tagged `empirical` or `derived` only if you retrieved the source and recorded the URL, table, and retrieval date in the source registry. Otherwise it is `hypothetical` or `simplified`, with a `TODO(calibrate)` in the registry. The same applies to benchmark numbers quoted in docs.
4. **Do not delete existing generated outputs** under `outputs/`. New layouts write to new paths (§5.1). Removing `outputs/<project>/{source,ground_truth,defects,manifests}` and `outputs/smoke` from the old layout is left to the owner. List those paths in the final report.
5. **Dependencies.** Allowed without asking:
   - removing a dependency you have proven unused with `grep`;
   - adding `duckdb` usage, which is already declared;
   - adding dev-only `mypy`;
   - optional extras `s3` (`fsspec`, `s3fs`) and `docs` (`mkdocs-material`).

   Anything else counts as a stop-and-ask item.
6. **Tests are the safety net.** Don't delete a test without replacing the invariant it covered. Record each replaced or removed test → replacement mapping in `docs/plans/test-migration.md`.
7. **Stop-and-ask conditions.** Record the question in the execution log, skip to the next independent work item, and surface all questions in the final report:
   - any data source that requires an account, credentialed access, or accepting license terms (MIMIC-IV, purchased HCUP files);
   - changing an accepted decision in §3;
   - an acceptance criterion you cannot meet after a genuine attempt. Record measurements and continue.
8. **Smallest coherent change.** Don't restructure code outside the scope of the current work item. Large rewrites are expected in the engine, simulation, and export modules, and are in scope.
9. **Toolchain.** Python ≥ 3.11, `uv`. Commands:
   ```bash
   uv sync
   uv run pytest -q
   uv run ruff check .
   uv run ruff format --check .
   ```
10. **DuckDB gotcha.** DuckDB renders `TIMESTAMPTZ` in the session's local zone. Start every validation query with `SET TimeZone='UTC';`. It is a display artifact, not data corruption.

---

## 1. Current state (verified 2026-11-28)

### 1.1 What works and should be preserved in spirit

| Area | Evidence |
|---|---|
| Name-keyed RNG streams; SHA-256 entropy, so streams are independent of `PYTHONHASHSEED` | `common/simulation/rng.py` |
| Ground truth kept separate from defect-injected source, with a defect manifest that uses a stable `row_key` | `common/exporters/defects.py:13`, both `pipeline.py` files |
| Run identity hashes config, period, seed and defects | `projects/*/pipeline.py:_run_identity` |
| Effective-dated license, network and coverage checks in routing | `projects/behavioral_telehealth/simulation/scheduling.py` |
| Pre-drawn per-patient randomness, which decouples scenarios from RNG consumption | `projects/hospital_system/simulation/adt.py:23` (`PatientArrival`) |
| DST-safe datetime construction through UTC | `adt.py:574-587` |
| Validation primitives: PK, required fields, foreign keys, temporal order, interval overlap, occupancy | `common/validation/checks.py` |
| Test suite | 154 passing; `ruff check` passes |

### 1.2 Measured facts about shipped outputs (seed 42, defects on)

| Project | Fact | Consequence |
|---|---|---|
| hospital | Occupancy 0.151 against a 0.70 target. ICU 0.50; other departments 0.07–0.23. | No capacity pressure. |
| hospital | Mean and maximum arrival-to-admit wait are **0.0 h** | No queues, so bottleneck questions can't be answered |
| hospital | 0 of 25,000 patients arrive more than once; arrivals consume the patient pool 1:1 (`adt.py:192-207`) | **Readmissions are impossible** (SPEC §12 Q8) |
| hospital | Arrivals end 2025-12-19, so the pool is exhausted; December 2025 has 877 arrivals against about 1,100 in neighboring months | Truncates the forecast tail (review N-2) |
| hospital | `bed_closure` has 0 rows; the default config has no scenarios | Scenarios are never exercised |
| hospital | `staffing_reduction` 0.5 gives p99 wait 366 h; 0.8 gives median 1,716 h. Nothing balks or diverts. | Scenarios are a cliff (review N-3) |
| hospital | Acuity is drawn but not exported. Bed turnover is simulated but not emitted. All 523 beds are `available`. No discharge barriers. Staffing is not coupled to ADT (`pipeline.py:74`). | Many SPEC §13–§16 inputs are missing |
| telehealth | Each of 5,878 patients has exactly 1 appointment; services are spread roughly evenly | No follow-ups or continuity |
| telehealth | 413,837 slots, 5,011 booked (≈1.2% utilization) | Capacity never binds (review N-4) |
| telehealth | `claim_denial_rates: {}` gives a flat ~9.5% first-pass denial rate for all plans | Q8 is meaningless |
| telehealth | 0 `late_arrival` defects, because no table has `recorded_at` or `occurred_at` (`defects.py:152`) | Review N-5 |
| telehealth | All slots use the period time zone (America/New_York) regardless of provider or patient state | SPEC §22 is violated |
| both | No `source_created_at`, `source_updated_at` or `_extracted_at` columns. Outputs are overwritten in place at `outputs/<p>/<category>/<system>/<entity>.<fmt>` (`exporter.py:39`). | No daily incremental contract |
| both | `generate_incremental` (hospital `pipeline.py:97`) only batches arrival draws, then runs once; it writes nothing. `Checkpoint`, `EventLog`, `StateMachine` and `StateStore` are unused outside tests. | No incremental mode |
| both | Synthea: only a command builder (`common/generators/synthea.py`), never called. Reference data: one placeholder YAML. No source registry. | SPEC §3–§4 not met |
| both | `docs/` is empty. Dockerfile CMD is a placeholder. README says Phases 2–5 are TBD. `HANDOFF.md` makes claims that are false (§1.3). | SPEC §27 not met |

### 1.3 False or overstated claims in `outputs/HANDOFF.md`

These must not survive into the new generated handoff report.

- It lists a `discharge_delay` entity, which doesn't exist.
- It cites `bed_closure` as staffed-bed evidence, but it has 0 rows.
- "Readmission rates: patient across multiple `bed_assignment`s": only intra-stay ED→inpatient transfers exist.
- "Defects cover … late-arrival": true for hospital only.
- "Throughput bottlenecks", "Staffed-bed allocation", "Demand vs capacity mismatch" and "7–30 day forecast" are listed as supported. They are not, at current parameters (N-3, N-4, N-2).

---

## 2. Findings register → work items

Every finding has a home. "WI" refers to §8.

### 2.1 Follow-up verification review

| ID | Severity | Finding | Resolution | WI |
|---|---|---|---|---|
| N-1 | High | Telehealth scheduler is quadratic. The `pointer` cache (`scheduling.py:318-325`) doesn't advance past slots rejected for effective-date or weekly-cap reasons (`:345,:352,:364,:376`), so 153M `datetime.date()` calls happen at 200/20k. | The scheduler is rewritten on the day-stepped engine with indexed availability. Performance budget in §9.6. | M4-4, M8-3 |
| N-2 | High | Hospital demand is capped by `num_patients`; the warning isn't surfaced | Patients are created by the demand process, with no fixed pool. Truncation becomes impossible. A test asserts no `RuntimeWarning`s in default runs. | M3-2 |
| N-3 | High | No baseline queue; staffing scenarios are a cliff | Calibrate with Little's law to target bands. Add ED boarding, LWBS hazard, elective cancellation and diversion so service degrades gradually. Scenario sweep test. | M3-3, M3-4, M3-9 |
| N-4 | Medium | Telehealth capacity never binds; HANDOFF omits this | Slots are published against provider capacity. Demand is calibrated by state, with a warm-start panel. HANDOFF is generated from data. | M4-3, M4-10, M7-5 |
| N-5 | Medium | `late_arrival` is a no-op for telehealth | Every table carries `source_updated_at` and the batch contract; late arrival is redefined at batch level (§5.6) | M1-2, M5-2 |

### 2.2 Carried-over items from the review (CO-*)

| ID | Item | Resolution | WI |
|---|---|---|---|
| CO-1 | Pipeline helpers duplicated in both pipelines (`_to_df`, `_normalize_gap_datetimes`, `_detect_timezone`, `_stringify_nested`, `_run_identity`, `_injectable_columns`, `_defect_manifest_df`) | Move to `common/` (`common/exporters/frames.py`, `common/config/identity.py`). Pipelines are replaced by engine projects anyway. | M0-3 |
| CO-2 | `_DEFECT_MANIFEST_SCHEMA` names `source_index`, which no longer exists. An empty run writes different columns from a real one. `injected_value` is Null-typed in telehealth. | A single explicit manifest schema (§5.6.3) that is always used, with `Utf8` value columns | M0-4, M5-3 |
| CO-3 | `ScenarioConfig.kind` is a free string, so typos are ignored | A per-project `Literal`/`Enum` of kinds; unknown kinds raise | M0-5 |
| CO-4 | `RunConfig` is defined but unused by `scripts/generate.py` | Replaced by `ProjectRunConfig` (ADR-011), which the CLI uses | M2-7 |
| CO-5 | Ruff runs default rules only; no type checker | Enable `E,F,W,I,B,UP,SIM,RUF,DTZ`. Add `mypy` (dev), strict on `common/simulation/kernel.py`, `common/engine/*` and `common/contract/*`. | M0-2 |
| CO-6 | `generate_incremental` is not incremental | Superseded by the engine (ADR-001) | M2 |
| CO-7 | `EventLog`, `StateMachine`, `SimulationState` and checkpoint helpers are unused | `StateMachine` is adopted for lifecycle enforcement (ADR-008). `EventLog`, `StateStore` and pickle checkpoints are replaced by kernel, state tables and Parquet checkpoints. Delete the replaced modules and their tests only after the replacement tests exist. | M2-1..M2-4 |
| CO-8 | Telehealth pipeline is `list[dict]` | Allowed internally. Emission goes through typed `BatchWriter` frames. Hot paths (slot indexes) must not do per-row `dict` scans. | M4-4 |
| CO-9 | `_injectable_columns` reads keys from the first record only; FK columns never corrupted; `out_of_order` only reorders file rows | Catalog-driven defect eligibility (§5.6). `id_mismatch` covers FKs. `out_of_order` is redefined as cross-batch inversion. | M5-1, M5-2 |
| CO-10 | Hospital `PatientGenerator` seeded with the raw master seed (`pipeline.py:55`) | All seeding goes through `RNGManager.keyed()` / `derive_seed()` (ADR-003) | M2-3 |
| CO-11 | Two files fail `ruff format --check` (`behavioral_telehealth/pipeline.py:400`, `simulation/scheduling.py:283`) | Run `uv run ruff format .` | M0-1 |

### 2.3 Architecture review findings (F-*)

| ID | Finding | WI |
|---|---|---|
| F-1 | No `source_*` or `_extracted_at` timestamps, date partitions, or CDC semantics. Outputs overwritten in place. | M1-2, M2-5 |
| F-2 | Hospital: no readmissions, no queues, acuity not exported, no bed status or cleaning events, no discharge coordination, no elective schedule or ambulatory, finance is staffing-cost only | M3 |
| F-3 | Hospital: staffing not coupled to staffed beds; no absences, overtime, float pool or agency | M3-6 |
| F-4 | Telehealth: one appointment per patient; no follow-ups, reschedules, offers, accept/decline, waitlist entity, outreach, preferences, eligibility verification or policy versions | M4 |
| F-5 | Telehealth: slot state is final-only. `slot_status_history` is computed (`scheduling.py:249`) but never exported. | M4-4 |
| F-6 | Telehealth: no per-state time zones; patients in CA are booked on ET wall-clock | M4-2 |
| F-7 | Four entities have no PK: `claim_event`, `appointment_status_history`, `state_license`, `network_participation`. Also `provider_schedule`, `time_off`, `patient_coverage`, `bed_closure`. | M1-1 |
| F-8 | Slot IDs are period-dependent: `SLOT_{index}` is assigned provider-by-provider over the whole period (`generators/schedule.py:113-135`), so extending the horizon renumbers slots | M1-3 |
| F-9 | ID widths too small for scale profiles (`PAT_{:05d}` in hospital) | M1-3 |
| F-10 | Synthea not integrated; no reference registry or calibration | M6 |
| F-11 | Only 4 of 13 SPEC §20 defect types | M5 |
| F-12 | Docs, ERDs, assumption registry, Docker, README and HANDOFF missing or stale | M7 |
| F-13 | Telehealth has 8 plans; SPEC §10 says 15 | M4-1 |
| F-14 | Unused dependencies: `scipy` and `pyarrow` are not imported; `duckdb` is declared but unused. `simpy` is used only by hospital ADT. | M0-6, after ADR-002 |

---

## 3. Decisions: defaults accepted by the owner (2026-11-28)

The owner accepted all defaults below (D-1 to D-8) on 2026-11-28. They are binding. Changing one is still a stop-and-ask item (rule 0.2.7).

| # | Decision | Default (use this) | Rationale |
|---|---|---|---|
| D-1 | Hospital scale conflict: SPEC §17 says 25k patients, 500 beds, 24 months. At realistic occupancy (~0.8) and an ALOS of roughly 4.5–5 days (to be verified against HCUP and recorded), 500 beds need ≈80 admissions/day, about 58k admissions in 24 months, well above 25k unique patients. | **Keep beds (~500) and realism. Patient count is derived** (expect 50k–100k unique including ED treat-and-release). Add a `scale_profile: small` with ~200 beds that lands near 25k unique patients. | SPEC §17 calls these "configurable MVP defaults". Realism of capacity is the project's core value (SPEC §12). Record the arithmetic in `docs/calibration.md`. |
| D-2 | Telehealth scale: 10k patients, 100 providers and 12 months can't reach meaningful utilization from new patients alone | **10k newly referred patients in the 12-month window, plus a warm-start existing panel** loaded at go-live (`initial_panel_size`, calibrated). Panel patients appear in the day-0 snapshot with `source_created_at` before start and active care episodes. | This is how a real practice looks at system cut-over. It keeps SPEC §10's 10k. |
| D-3 | Simulation start dates | Telehealth `start_date: 2025-12-01`; hospital `start_date: 2024-12-01`. Both bootstrap through "yesterday" relative to the run date, then advance daily. Dates are fixed in config for reproducibility. | Bootstrapped history reaches the present (≈12 and ≈24 months as of late 2026) and keeps growing. |
| D-4 | SimPy | **Replace with a small serializable event-calendar kernel** (ADR-002) and remove `simpy` from dependencies | SimPy processes are Python generators and can't be checkpointed |
| D-5 | Landing formats | Native format per source system (§5.1.2), with Parquet always written alongside (`formats: [native, parquet]`, configurable) | Realism for dlt ingestion plus convenience |
| D-6 | Per-source-system identifier namespaces (e.g. claims member ID ≠ intake patient ID) | **Shared internal IDs in MVP**, with `id_mismatch` defects for format variance. System-native ID namespaces plus a crosswalk table are COULD (M5-6). | Contains complexity |
| D-7 | Storage | Local filesystem required. `--out s3://…` via `fsspec` is SHOULD (optional extra). | The generator stays independent of downstream infrastructure |
| D-8 | Marketing (SPEC §7G) | SHOULD, after the core telehealth flow | Marked optional in the spec |

---

## 4. Architecture decision records

### ADR-001: Day-stepped live-forward engine; bootstrap equals N steps

- **Context.** SPEC §21 requires incremental generation that preserves state and doesn't regenerate everything. The current code is one-shot.
- **Decision.** Each project implements `advance_one_day(state, day) -> (state', emissions)`:
  - Bootstrap is `init(start_date)` followed by repeated `advance_one_day` through the target date.
  - The daily job is the same call for the next day.
  - There is **no** separate historical code path.
- **Consequences.**
  - Continuity holds by construction.
  - Acceptance test: N days with a disk round-trip of state between every day (separate processes) must give **byte-identical data content** to N days in one process.
  - Content is compared by canonical row hashes (§9.2), not file bytes, because Parquet metadata can embed library versions.
- **Escape hatch.** None. This is the core requirement.

### ADR-002: Serializable event-calendar kernel replaces SimPy

- **Context.**
  - SimPy models entities as generator coroutines, which can't be serialized.
  - Resuming across processes would mean re-hydrating processes into equivalent suspension points, and tie-breaking by SimPy's internal event IDs would differ across day boundaries.
  - SPEC §3 asks to "evaluate whether each technology is necessary".
- **Decision.** Implement `common/simulation/kernel.py`:
  ```python
  @dataclass(frozen=True, order=True)
  class ScheduledEvent:
      at_us: int  # UTC epoch microseconds
      priority: int  # tie-break class, lower first (see table)
      seq: int  # monotonic, persisted counter → total order
      kind: str  # handler key, e.g. "hs.discharge_due"
      key: str  # entity key, e.g. encounter_id
      payload: str  # canonical JSON (sort_keys=True, no floats with >6 dp)


  class EventCalendar:  # heap; to_frame()/from_frame() round-trip
      def schedule(self, at, priority, kind, key, payload=None) -> int: ...
      def cancel(self, seq: int) -> None: ...  # tombstone set, persisted
      def pop_due(self, until_us: int) -> Iterator[ScheduledEvent]: ...


  class Engine:
      def register(self, kind: str, handler: Callable[[Ctx, ScheduledEvent], None]) -> None: ...
      def on_day_start(self, hook) -> None: ...  # e.g. generate arrivals, publish slots
      def on_day_end(self, hook) -> None: ...  # e.g. snapshots
      def run_day(self, state: SimState, day: date) -> Emissions: ...
  ```
- **Handler contract.**
  - `Ctx` exposes `now`, `state`, `rng`, `emit(entity, record)`, `schedule(...)`, `cancel(seq)`, `transition(machine, entity_id, new_state)`.
  - Handlers must be pure functions of `(ctx, event)`: no globals, no wall clock, no unkeyed RNG.
- **Priority classes.** Same-timestamp ordering is part of the contract.

  | Priority | Class | Examples |
  |---|---|---|
  | 10 | Releases | discharge, bed-clean-complete, slot release, shift end |
  | 20 | State-changing completions | appointment outcome, claim adjudication |
  | 30 | Resource assignment attempts | bed assignment, booking, float assignment |
  | 40 | Arrivals and new requests | |
  | 50 | Scheduled future publications | slot publishing, shift schedule publishing |
  | 90 | Snapshots and observation | |

- **Resource queues** (beds, EVS cleaners, transfer slots) are explicit state tables ordered by `(priority, requested_at_us, seq)`. Assignment is a deterministic function `try_assign(resource_pool, queue)`, invoked after every release and every new request.
- **Consequences.** Remove `simpy` from `pyproject.toml`. Document this ADR in `docs/adr/0002-event-kernel.md`, including the alternative considered.
- **Alternative rejected.** SimPy with process re-hydration at day boundaries. Rejected because suspension points are implicit in code, tie ordering depends on internal event IDs, and every process must be rewritten as a resumable state machine anyway.
- **Escape hatch.** None.

### ADR-003: Keyed (counter-based) randomness; no long-lived sequential streams

- **Context.** Sequential streams make outcomes depend on how much was drawn before, which couples days and entities and complicates checkpointing.
- **Decision.** Add `RNGManager.keyed(name: str, *key: str | int) -> np.random.Generator`, built from `SeedSequence([master, _entropy(name), *map(_key_entropy, key)])`.
  - **Entity-lifetime parameters** come from `keyed("<domain>.<attr>", entity_id)` at creation. Examples: no-show propensity, LOS units, preference vectors, acceptance coefficients.
  - **Daily counts** come from `keyed("<domain>.daily_count", day.toordinal(), segment)`.
  - **Event-level draws** come from `keyed("<domain>.<event>", entity_id, occurrence_index)`.
  - Faker: seed per entity with `derive_seed(f"faker.{entity_type}:{entity_id}")`, or use pooled generation keyed by entity index, as done today.
  - Checkpoints then contain **no RNG state**. The `rng.stream()` API stays for tests and non-engine code only.
- **Enforcement.** A test greps `common/engine`, `projects/*/engine` and `projects/*/model` for `.stream(` and fails on any match.
- **Performance.** Constructing a `Generator` costs ~10–30 µs. Cache per `(name, key)` within a single `run_day` call only. Never across days.
- **Escape hatch.** Vectorized daily draws for very large tables (e.g. hospital shifts) may use one `keyed(name, day)` generator per day and draw arrays.

### ADR-004: Persisted state as tables (Parquet + JSON); no pickle

- **Decision.** `SimState` = `{tables: dict[str, pl.DataFrame], calendar: EventCalendar, counters: dict[str, int], meta}`.
- **Contents.** State holds only what future processing needs:
  - open or in-flight entities;
  - resource pools and queues;
  - published-but-unconsumed slots;
  - per-entity rolling summaries (e.g. `patient_summary.last_discharge_at`, `no_show_count`, `last_provider_id`);
  - the defect deferral queue (§5.6);
  - ID counters.

  Closed history lives in the ground-truth batches, not in state.
- **Checkpoint layout** (`outputs/<project>/state/`):
  ```
  state/
    CURRENT                       # text: "2025-03-14" (last complete checkpoint day)
    checkpoints/2025-03-14/
      meta.json                   # project, engine_version, schema_version, config_hash, seed,
                                  # through_day, counters, catalog_hash, created_at
      calendar.parquet
      tables/<name>.parquet
      CHECKSUMS.json              # sha256 per file
  ```
- **Atomicity.** Write `checkpoints/.tmp-<day>/`, fsync, rename. Update `CURRENT` last.
- **Retention.** Keep the last 14 daily checkpoints plus month-ends (configurable).
- **Guards.**
  - `advance` refuses to resume if `config_hash`, `catalog_hash` or `engine_version` differ, unless `--allow-config-change`. Overriding records a `config_change` row in `landing/_control/` with the old and new hashes, effective the next day.
  - Scenario overlays with `start > through_day` are allowed without the flag (§6.x scenarios).
- **Escape hatch.** None for pickle. State tables must be inspectable with DuckDB.

### ADR-005: Time model (UTC storage, explicit local zones, business days)

- **Storage.** Every exported timestamp is `Datetime("us", "UTC")`. In CSV and NDJSON it is ISO-8601 with `Z`.
- **Local context.** Business-local dates are `Date` columns (e.g. `effective_date`, `shift_date`). Local zone context is an explicit column where meaningful: `facility.timezone`, `appointment.patient_timezone`, `appointment.provider_timezone`.
- **Business day** D is `[D 00:00, D+1 00:00)` in the project's `home_timezone`. Hospital home = facility zone (all facilities in one zone for MVP). Telehealth home = America/New_York (corporate) for batch boundaries only.
- **Telehealth state zones.**

  | State | Zone | Documented simplification |
  |---|---|---|
  | NY | America/New_York | |
  | FL | America/New_York | Panhandle Central time ignored |
  | IL | America/Chicago | |
  | TX | America/Chicago | El Paso Mountain time ignored |
  | CA | America/Los_Angeles | |

  - Provider templates are defined in the provider's home zone.
  - Patient preferences are in the patient's zone.
  - Matching compares UTC instants.
- **Timestamp roles.** Every timestamp field in the catalog declares one `ts_role`:

  | `ts_role` | Meaning |
  |---|---|
  | `occurred` | When it actually happened (simulated truth) |
  | `recorded` | When the source system wrote it (`= source_created_at` for events) |
  | `scheduled` / `planned` | A future-dated plan known at publish time |
  | `effective_start` / `effective_end` | Validity interval |
  | `source_created` / `source_updated` | Record bookkeeping for mutable entities |
  | `extracted` | `_extracted_at` |

  This replaces ad-hoc naming and drives validation, leakage tests (§9.4) and docs.
- **Extraction time.** The batch for D has `_extracted_at` = D+1 at `extract.cutoff_local` (default 02:00 local), converted to UTC.
- **DST and midnight.** All durations are computed in UTC microseconds. Shifts spanning midnight keep `shift_date` = local start date. A test covers both DST transitions in every project.

### ADR-006: Landing contract with table classes (CDC events, entities, snapshots, reference)

Binding detail is in §5. Summary:

- Each catalog entity declares `load_class ∈ {event, entity, snapshot, reference}`.
- Every landing row carries `_batch_id`, `_delivery_seq` and `_extracted_at`. Entities also carry `_op`.
- Daily batches are partitioned by delivery date and closed by a control file.
- Exports are idempotent: re-running a day reproduces the same content hashes.

### ADR-007: Ground truth and latent outputs

- `ground_truth/` mirrors landing (same entity schemas, same batch partitioning) **without** defects. It also adds:
  - `ground_truth/latent/<name>/batch_date=D/…`: hidden variables, e.g. true acuity, no-show propensity, acceptance coefficients, routing policy parameters, LOS draws, readmission hazard multipliers;
  - `ground_truth/scenarios/scenario_log.parquet`: which scenario was active, when, and with what magnitude.
- Ground truth and landing are siblings, never nested. The operations guide (§11) says ground truth must live in a separate bucket or prefix with no read grant to ingestion roles.
- `shd truth --as-of D --entity X` materializes the current state of entity X as of D from ground-truth batches. Used by validation and consumer emulation.

### ADR-008: Lifecycle state machines are enforced

- Adopt `common/simulation/state_machine.py`. Every mutable entity's status column has a declared machine in its project's `model/lifecycles.py`:
  - telehealth: appointment, scheduling_request, offer, waitlist_entry, claim, intake;
  - hospital: encounter, bed, bed_request, discharge_plan, planned_shift.
- Handlers change status only through `ctx.transition(...)`. An illegal transition raises in ground truth. Defects can't create illegal transitions, though out-of-order delivery can make them appear so downstream.
- The machines are rendered as Mermaid in docs (§10) from the same definitions.

### ADR-009: Identifier conventions

- IDs are `<PREFIX>_<zero-padded counter>`, at least 8 digits (`PAT_00000123`), from persisted counters. Counters advance deterministically because processing order is total (ADR-002).
- Exception: **slots use content-derived IDs**, `SLOT_<provider_id>_<YYYYMMDDTHHMM UTC>`. Slots are published on a rolling horizon, so counter order would depend on publication timing.
- Prefixes are unique per project, so telehealth and hospital IDs never collide in format or meaning (SPEC §2 independence). Telehealth prefixes start with `T` (`TPAT_`, `TPRV_`, `TAPT_`); hospital prefixes start with `H` (`HPAT_`, `HENC_`, `HBED_`).
- Every table has a single-column PK named `<entity>_id`. Composite natural keys are also declared as `unique_keys` in the catalog (e.g. `(provider_id, state, license_number)`).

### ADR-010: Catalog is the single source of truth

Extend `common/schemas/dataset.py`:

```python
class FieldSpec(BaseModel):
    name: str
    dtype: str
    required: bool = True
    primary_key: bool = False
    foreign_key: str | None = None  # "entity.field"
    ts_role: TsRole | None = None  # ADR-005
    domain: list[str] | None = None  # categorical domain (validated)
    description: str  # REQUIRED (docs test enforces non-empty)
    defect_eligible: bool = True  # missing/inconsistent/... may target it
    pii_synthetic: bool = False  # names/phones/emails (synthetic) — docs flag


class DatasetSpec(BaseModel):
    name: str
    source_system: str
    load_class: LoadClass
    grain: str  # REQUIRED
    business_purpose: str
    update_behavior: str
    known_imperfections: list[str]
    downstream_uses: list[str]
    unique_keys: list[list[str]] = []
    native_format: Literal["csv", "ndjson", "parquet"]
    status: Literal["implemented", "planned"]
    snapshot_cadence: Literal["daily", "weekly", "monthly"] | None = None
    fields: list[FieldSpec]
```

- Catalogs move to `projects/<p>/catalog.py`. `common/schemas/catalog.py` is removed after migration.
- Validation derives PK, FK, domain and required checks from the catalog. The hand-written `ri_checks` lists in both pipelines are deleted.
- Docs (data dictionary, ERD, grain/key tables) are generated from the catalog.

### ADR-011: One run configuration model and one CLI

```yaml
# projects/<p>/run.yaml  (loaded into ProjectRunConfig; model params stay in config/default.yaml)
project: hospital_system
seed: 42
model_config: projects/hospital_system/config/default.yaml
simulation: {start_date: 2024-12-01, home_timezone: America/Chicago, warmup_days: 60}
extract:   {cutoff_local: "02:00", snapshot_weekday: 6, formats: [native, parquet]}
output:    {root: outputs}
checkpoint:{every_days: 1, retain_daily: 14, retain_month_end: true}
defects:   {enabled: true, rates: {...}, schema_drift: [...], partial_batch_rate: 0.01, replay_rate: 0.005}
scenarios: [ {name: winter_surge_2025, kind: seasonal_surge, start: 2025-01-06, end: 2025-02-14, magnitude: 0.15, targets: {facility: FAC_00000001}} ]
```

CLI: `scripts/shd.py`, run as `uv run python -m scripts.shd <command>`.

| Command | Behavior |
|---|---|
| `init --run projects/<p>/run.yaml` | Creates state at `start_date - 1` and writes the day-0 batch (reference and snapshot classes, warm-start panel) |
| `advance --run … --through YYYY-MM-DD\|yesterday\|today` | Catch-up loop over every missing day. A no-op if already there. Exit codes: 0 ok, 2 config mismatch, 3 validation error in ground truth. |
| `rebuild --run … --from YYYY-MM-DD` | Restores the checkpoint for `from-1`, re-runs, and **asserts identical content hashes** for already-delivered batches (idempotency proof) |
| `validate --run … [--batch D \| --full]` | §9 |
| `status --run …` | Shows through-day, last batch, pending deferrals, counters |
| `truth --run … --as-of D --entity X` | ADR-007 |
| `docs [--check]` | Regenerates the generated docs; `--check` fails if they are stale |
| `report --run …` | Generates `outputs/<p>/HANDOFF.md` from computed metrics (§9.8) |
| `bench` | §9.6 |

`scripts/generate.py` is deleted after `shd` reaches parity. `scripts/data_dictionary.py` is folded into `shd docs`.

### ADR-012: Defects are injected per batch, stateful, and reconciled

- Defects are applied to each clean batch to produce the delivered batch.
- Stateful defects keep a persisted `defect_state` in the checkpoint: deferred rows for late arrival, scheduled schema-drift activations, replay queue.
- Defect randomness comes from `keyed("defects.<type>", entity, batch_date)`.
- The defect manifest is keyed by business key, not file position (§5.6.3).
- Validation reconciles every landing finding to a manifest row. An unexplained finding is a generation bug (SPEC §26 "separate failures").

### ADR-013: Synthea as optional clinical backstory, with fallback

- **Integration mode** (`clinical.synthea.enabled: true` plus jar present):
  1. Pre-generate a Synthea CSV population once per seed into `reference_data/synthea/<seed>/` (gitignored).
  2. Each time the engine creates a patient, it deterministically matches a Synthea person by `(sex, age band, state)`, keyed by `patient_id`.
  3. The matched person supplies **prior history only**, before the patient's first simulated contact: conditions, medications, observations and allergies. It is exported as an `external_history` set in the EHR system with `source = "synthea_import"`.
  4. Synthea encounters **after** the first simulated contact are discarded. The engine's encounters are authoritative, which satisfies SPEC §13B "reconcile rather than duplicate".
- **Fallback** (default in CI): the built-in simplified clinical generators. Tests use a tiny hand-made Synthea-schema CSV fixture of about 5 persons, committed under `tests/fixtures/synthea/`.
- Docker image: build arg `WITH_SYNTHEA=1` downloads a pinned Synthea release jar and verifies its checksum.

### ADR-014: Calibration through targets, formulas and registry

- Every behavioral parameter lives in `config/default.yaml`. A sidecar `config/assumptions.yaml` entry for each leaf key gives: `units`, `meaning`, `tag` (`empirical|derived|simplified|hypothetical|stress`), `provenance` (`source_id` from the registry, or `null`), and `rationale`.
- A test walks the config tree and fails if any leaf lacks an assumption entry. This makes "no magic numbers" checkable.
- Calibration targets (§6.H, §6.T) go in `config/calibration_targets.yaml`, also registry-tagged. Statistical validation checks them.
- Calibration scripts (`scripts/calibrate_<project>.py`) compute derived parameters (e.g. arrival rates from Little's law) and write `config/calibrated.yaml`, which overlays default. Each script records its formula and inputs in the output file's header.

---

## 5. Contracts (binding)

### 5.1 Output layout

```
outputs/<project>/
  landing/                                   # what downstream ingests (dlt → S3 / Databricks)
    <source_system>/<entity>/batch_date=YYYY-MM-DD/
        part-<batch_id>-d<delivery_seq>.<ext>          # native format (csv|ndjson|parquet)
        part-<batch_id>-d<delivery_seq>.parquet        # if formats includes parquet and native≠parquet
    _control/
        batches/<batch_id>-d<delivery_seq>.json        # batch control record (§5.4)
        batch_log.ndjson                                # append-only log of control records
        config_changes.ndjson
  ground_truth/                              # clean mirror + latent + scenario log (never ingested)
    <source_system>/<entity>/batch_date=YYYY-MM-DD/part-<batch_id>.parquet
    latent/<name>/batch_date=YYYY-MM-DD/part-<batch_id>.parquet
    scenarios/scenario_log.parquet
  defects/batch_date=YYYY-MM-DD/defect_manifest.parquet
  state/ …                                   # ADR-004
  validation/batch_date=YYYY-MM-DD/{ground_truth,landing}_report.json
  validation/full/<timestamp>/…
  manifests/run_manifest.json                # cumulative generation manifest (§5.5)
  HANDOFF.md                                 # generated (shd report)
reference_data/…                             # external sources, registry, calibration (M6)
```

#### 5.1.2 Native formats by source system (default; configurable)

| Project | Source system | Native | Note |
|---|---|---|---|
| telehealth | `intake_system` | csv | |
| telehealth | `credentialing_system` | csv | Snapshot class dominates |
| telehealth | `insurance_system` | ndjson | `eligibility_*` are API-style JSON payloads (nested `coverage` object) |
| telehealth | `scheduling_system` | csv | |
| telehealth | `ehr_system` | ndjson | FHIR-flavored field names allowed, but the catalog is authoritative |
| telehealth | `revenue_system` | csv | `remittance` is 835-flavored, flattened |
| telehealth | `marketing_system` | csv | SHOULD |
| hospital | `org_system` | csv | |
| hospital | `ehr_system` | ndjson | |
| hospital | `adt_system` | ndjson | HL7-ish `event_code` column (A01 admit, A02 transfer, A03 discharge, A04 register, A11 cancel admit, A13 cancel discharge) |
| hospital | `bed_management` | parquet | |
| hospital | `workforce_system` | csv | |
| hospital | `discharge_coordination` | ndjson | |
| hospital | `scheduling_system` | csv | Electives and ambulatory |
| hospital | `finance_system` | csv | |

### 5.2 Standard columns

| Column | Type | On | Meaning |
|---|---|---|---|
| `_batch_id` | Utf8 | all landing rows | Logical batch, `<PROJ>_<YYYYMMDD>` (`BT_20250314`, `HS_20250314`) |
| `_delivery_seq` | Int32 | all | 1 normally; ≥2 for re-deliveries (replay, partial-failure redelivery) |
| `_extracted_at` | Datetime UTC | all | Extraction instant of this delivery |
| `_op` | Utf8 ∈ {I,U,D} | `entity` class | Change type; the row is the **full image** after the change (D = last image) |
| `source_created_at` | Datetime UTC | `entity`, `snapshot` | First creation in the source system |
| `source_updated_at` | Datetime UTC | `entity`, `snapshot` | Last modification in the source system |
| `occurred_at` | Datetime UTC | `event` | Truth time of the event |
| `recorded_at` | Datetime UTC | `event` | Source write time (≥ `occurred_at`; lag modeled) |

Ground-truth partitions carry the same columns, with `_delivery_seq = 1` and no defects.

### 5.3 Table classes

| Class | Delivered | Downstream pattern (documented, not built) | Examples |
|---|---|---|---|
| `event` | Append-only rows whose `recorded_at` falls in the batch window | dbt `incremental`, `unique_key=<entity>_id`, dedupe on `_batch_id, _delivery_seq` | `adt_event`, `appointment_event`, `claim_event`, `slot_event`, `bed_event`, `eligibility_response`, `outreach_event`, `attendance_event`, `payment` |
| `entity` | One row per change (I/U/D) whose `source_updated_at` falls in the window | `incremental` merge on PK ordered by `source_updated_at, _extracted_at, _delivery_seq`; deletes via `_op='D'` | `appointment`, `claim`, `intake`, `scheduling_request`, `encounter`, `bed_assignment`, `patient`, `waitlist_entry` |
| `snapshot` | Full image every `snapshot_cadence` (default weekly on `snapshot_weekday`) and on day 0. Changes between snapshots are **not** delivered. | dbt `snapshot` (SCD2, `check` strategy) | `provider`, `state_license`, `network_participation`, `employee`, `department`, `bed`, `plan` |
| `reference` | Day 0, then only on change (full image) | Seed-like full refresh | `payer`, `service_code`, `fee_schedule`, `holiday_calendar`, `bed_type_compatibility`, `staffing_requirement` |

**Batch window rule.** The batch for D includes:

- rows with the class time (`recorded_at` or `source_updated_at`) in `[D 00:00, D+1 00:00)` local;
- minus rows deferred by `late_arrival`;
- plus deferred rows whose release day is D;
- plus snapshot and reference images due on D.

A row's time is never later than its batch cutoff. That is the leakage invariant in §9.4.

### 5.4 Batch control record (`_control/batches/<id>-d<n>.json`)

```json
{"batch_id":"HS_20250314","delivery_seq":1,"batch_date":"2025-03-14","project":"hospital_system",
 "window_start":"2025-03-14T05:00:00Z","window_end":"2025-03-15T05:00:00Z",
 "extracted_at":"2025-03-15T07:00:00Z","status":"complete|partial|replay",
 "engine_version":"…","config_hash":"…","catalog_hash":"…","seed":42,
 "entities":[{"entity":"adt_event","source_system":"adt_system","rows":341,
              "files":[{"path":"…","format":"ndjson","sha256":"…","content_hash":"…"}],
              "schema_version":3}],
 "missing_entities":[], "redelivers":null}
```

- **Write order:** data files first, control record last. Consumers treat a delivery as present only once its control record exists. That is the `_SUCCESS` semantics, documented in the consumer guide.
- **`status=partial`** lists `missing_entities`. A redelivery appears later with `delivery_seq=2` and `redelivers: {"batch_id":…, "entities":[…]}`.

### 5.5 Run manifest (cumulative)

`manifests/run_manifest.json` holds:

- project, seed, `config_hash`, `catalog_hash`, `engine_version`;
- `source_versions` from the reference registry and Synthea version;
- `start_date`, `through_day`;
- per entity: schema (field name and type list), cumulative row counts for landing and ground truth, last batch;
- validation summary;
- `generated_at`.

It is updated atomically at the end of each `advance`. SPEC §25 metadata is met by this file plus the control records.

### 5.6 Defects

#### 5.6.1 Catalog of defect types (all 13 from SPEC §20)

| Type | Scope | Semantics | Manifest `details` |
|---|---|---|---|
| `duplicate` | row, same delivery | Exact copy of a row in the same file | `duplicate_of_pk` |
| `cross_batch_duplicate` | row | Copy re-delivered in a later batch (1–3 days) with that batch's `_batch_id` | `original_batch_id` |
| `missing` | cell | A `defect_eligible`, non-PK cell set to null | `column, original_value` |
| `inconsistent_category` | cell | Domain value re-spelled (`F`/`female`/`Female `; `Medication Management`/`MED MGMT`) from a per-field variant map in config | `column, original_value, injected_value` |
| `inconsistent_date_format` | cell, CSV only | Timestamp written as `MM/DD/YYYY HH:MM` (local, no offset) or a date as `YYYYMMDD` instead of ISO | `column, injected_format` |
| `delayed_event` | row, event class | `recorded_at` pushed beyond the normal lag (heavy tail, hours–days). The row lands in the batch of its new `recorded_at`. | `original_recorded_at, delay_hours` |
| `out_of_order` | entity sequence | Cross-batch inversion: a later lifecycle event of an entity is delivered in a batch before an earlier one (e.g. `discharged` before `admitted`). Achieved by deferring the earlier event. Within-file shuffles are also applied, as a no-op for correctness. | `inverted_with_pk` |
| `late_arriving` | row | Extraction miss: a row with in-window time is delivered k ∈ [1, 7] days later, with its original timestamps | `due_batch_id, delivered_batch_id` |
| `id_mismatch` | cell, FK or PK in one system | Format variance (`TPAT_00000123` → `tpat-123`, leading zeros stripped) or an orphan FK. Applies to FKs and to PK copies in other systems. | `column, original_value, injected_value` |
| `retroactive_correction` | entity row | First delivery carries a wrong value (e.g. wrong `total_charge`, wrong discharge time). A later `U` row with a later `source_updated_at` corrects it. Distinct from natural business corrections (A11/A13 cancels, appointment edits), which are ground truth. | `column, wrong_value, corrected_in_batch` |
| `historical_attribute_change` | snapshot entity | A snapshot shows an attribute change whose *effective* time is in the past (e.g. license number re-issued effective 30 days ago). Natural SCD changes (patient moves, provider name change) are ground truth and logged in `scenario_log`, not as defects. | `column, effective_from` |
| `schema_drift` | entity | Scheduled in config: add a nullable column, rename a column, or widen a type (Int→Float, Date→Datetime string), from a given batch onward. The control record bumps `schema_version`. | `change, from_batch` |
| `partial_batch_failure` | batch | One or more entity files missing from a delivery (`status=partial`), redelivered as `delivery_seq=2` 1–2 days later | `missing_entities` |
| `replayed_batch` | batch | A prior delivery's files re-sent byte-identically under a new `batch_date` partition (same `_batch_id`, same `_delivery_seq`) with a control record `status=replay` | `replayed_batch_id` |

- **Rates** are configured per type with optional per-entity overrides. Defaults (MVP): row and cell types 0.5–1%; batch types 0.5–1% of batches; schema drift 2–3 scheduled events per project per year.
- **PKs are never nulled.** Defects never violate ground-truth state machines. They only distort the delivered representation.

#### 5.6.2 Natural vs injected

- **Real operational problems are ground truth, not defects:** legitimate denials, capacity shortages, LWBS, ADT cancel/correction events (A11/A13), appointment edits, patient moves.
- The defect manifest lists **only** injected representation defects.
- `docs/defects.md` contains this distinction table (SPEC §19, last paragraph).

#### 5.6.3 Manifest schema (always written, even when empty)

| Column | Type |
|---|---|
| `defect_id` | Utf8, `<batch_id>-d<seq>-<n>` |
| `batch_id`, `delivery_seq`, `batch_date` | Utf8, Int32, Date |
| `entity`, `source_system`, `defect_type` | Utf8 |
| `pk_value` | Utf8 (the row's PK as delivered *before* `id_mismatch`) |
| `column` | Utf8, nullable |
| `original_value`, `injected_value` | Utf8, nullable (canonical string form) |
| `details` | Utf8 (canonical JSON) |

---

## 6. Target datasets and behavior models

Priority legend: **M** = MUST (needed for a business question or a SPEC "Generate" bullet tied to one), **S** = SHOULD, **C** = COULD. All new entities are added to the catalog with full metadata (ADR-010). Entities not yet built are catalogued with `status: planned`.

### 6.H Hospital system

#### 6.H.1 Entities

| System | Entity | Class | Pri | Grain / notes |
|---|---|---|---|---|
| org_system | `facility` | snapshot | M | 1 per facility; `timezone`, `licensed_beds` |
| org_system | `service_line` | reference | M | Medicine, Surgery, Cardiovascular, Neuro, Ortho, Critical Care, Emergency |
| org_system | `department` | snapshot | M | Unit; `facility_id`, `service_line_id`, `cost_center_id`, `unit_type` (ed/icu/stepdown/medsurg/telemetry/periop), `licensed_beds` |
| org_system | `cost_center` | reference | M | Hierarchy: `parent_cost_center_id` |
| org_system | `room` | snapshot | S | Or `room_number` on `bed` |
| bed_management | `bed` | snapshot | M | `bed_type`, `is_physical`, `is_licensed`, `isolation_capable`; status is **not** here (use `bed_event`) |
| bed_management | `bed_type_compatibility` | reference | M | Patient class → allowed bed types (primary and overflow) |
| bed_management | `bed_event` | event | M | Status transitions: available→occupied→dirty→cleaning→available; blocked_maintenance; unstaffed; surge_open |
| bed_management | `bed_request` | entity | M | Queue entry: requested_at, priority, target dept, assigned_at, bed_id, cancelled_at, reason |
| bed_management | `bed_assignment` | entity | M | Occupancy interval: patient, bed, encounter, start, end |
| bed_management | `cleaning_request` | entity | M | EVS: requested, started, completed; assigned EVS staff |
| bed_management | `bed_closure` | entity | M | Maintenance or staffing closures: planned_at (known in advance), start, end, reason |
| bed_management | `capacity_snapshot` | event | M | Per department per shift boundary, **derived from state**: physical, licensed, staffed, occupied, blocked, dirty, available, queue_length |
| ehr_system | `patient` | entity | M | MRN, demographics, zip, `home_facility_id`; new patients created by demand (N-2) |
| ehr_system | `encounter` | entity | M | ED visit, inpatient stay, ambulatory visit, elective surgical case. `encounter_class`, `arrival_mode`, `esi_level`/acuity (exported, F-2), admit_dx, discharge_dx, `discharge_disposition` (home, home_health, snf, rehab, ama, expired, lwbs, transfer_out) |
| ehr_system | `encounter_diagnosis` | event | M | ICD-10-like simplified codes; principal/secondary |
| ehr_system | `procedure` | event | S | For surgical electives |
| ehr_system | `observation` | event | S | Triage vitals and acuity score (simplified) |
| ehr_system | `external_history` | event | S | Synthea prior history (ADR-013) |
| adt_system | `adt_event` | event | M | Types: registered (A04), triage, admit_decision, bed_requested, admitted (A01), transfer_requested, transferred (A02), medically_ready, discharge_order, discharged (A03), lwbs, left_ama, cancel_admit (A11), cancel_discharge (A13). Carries `from_department_id`, `to_department_id`, `bed_id`, `encounter_id`. |
| discharge_coordination | `discharge_plan` | entity | M | Per inpatient stay: created_at, expected_discharge_date (EDD, revised over time), medically_ready_at, discharge_order_at, discharged_at |
| discharge_coordination | `discharge_barrier` | entity | M | Type (snf_placement, home_health_setup, transport, med_rec, family_meeting, insurance_auth, pending_test), opened_at, resolved_at, owner_role |
| discharge_coordination | `post_acute_referral` | entity | M | Facility type, sent_at, accepted_at, declined_at, placed_at |
| discharge_coordination | `care_coordination_event` | event | S | Calls, meetings, med-rec completion, transport booked |
| workforce_system | `employee` | snapshot | M | role, home dept, employment_type (staff/float/agency/prn), fte, hire_date, term_date |
| workforce_system | `employee_qualification` | snapshot | M | employee × unit_type competency (governs float eligibility) |
| workforce_system | `shift_template` | reference | M | Day 07–19, Night 19–07 (12h RN); 8h variants |
| workforce_system | `staffing_requirement` | reference | M | Per unit_type per shift: patients per RN (**hypothetical, not safety standards**), min RN, min CNA |
| workforce_system | `planned_shift` | entity | M | Published 4 weeks ahead in 4-week schedule cycles (`published_at` = planned, known in advance) |
| workforce_system | `attendance_event` | event | M | clock_in, clock_out, callout, no_call_no_show, float_reassigned, overtime_extension |
| workforce_system | `staffing_fill` | entity | M | Gap fill per callout: method (float, overtime, agency, unfilled), filled_at |
| scheduling_system | `elective_case` | entity | M | Surgical or elective admission booked 7–45 days ahead: case_date, service, expected LOS class; status (scheduled, completed, cancelled_no_bed, cancelled_patient, rescheduled) |
| scheduling_system | `ambulatory_referral` | entity | S | Specialty clinic referral queue and waitlist |
| scheduling_system | `ambulatory_appointment` | entity | S | Scheduled, cancelled, no-show, completed |
| finance_system | `staffing_cost` | event | M | Per actual worked shift: regular, OT (1.5× hypothetical), agency premium |
| finance_system | `encounter_charge` | event | M | Room and board per bed-day by bed type, procedure charges (hypothetical charge master) |
| finance_system | `department_budget` | reference | M | Monthly budget by cost center (labor, supplies) |
| finance_system | `gl_department_expense` | event | S | Monthly GL extract |
| finance_system | `agency_invoice` | event | S | Weekly |
| reference | `holiday_calendar` | reference | M | US federal holidays (known in advance) |

#### 6.H.2 Patient flow

```mermaid
stateDiagram-v2
  [*] --> Registered: ED arrival / elective case day / direct admit
  Registered --> Triaged: ED (ESI assigned)
  Triaged --> InED: ED space assigned (queue if none)
  Triaged --> LWBS: wait-dependent hazard
  InED --> DischargedFromED: treat & release
  InED --> AdmitDecision
  AdmitDecision --> BoardingInED: bed_request queued (holds ED space)
  BoardingInED --> Admitted: compatible staffed bed available (overflow after threshold)
  Registered --> Admitted: elective with bed
  Registered --> ElectiveCancelled: no bed by cutoff → rescheduled
  Admitted --> TransferRequested: ICU→stepdown, etc.
  TransferRequested --> Admitted: transfer complete (new bed_assignment)
  Admitted --> MedicallyReady
  MedicallyReady --> DischargeBarriers: probability by disposition
  DischargeBarriers --> DischargeOrdered: all barriers resolved
  MedicallyReady --> DischargeOrdered
  DischargeOrdered --> Discharged
  Discharged --> [*]
  note right of Discharged: bed → dirty → cleaning_request → EVS queue → available
```

Key rules:

1. **Demand (fixes N-2).** Daily arrivals per facility are Poisson with rate `λ = base × monthly × weekday × holiday × scenario`, distributed over hours by a 24-hour profile in config.
   - Arrivals are drawn from new patients (created on demand) and returning patients.
   - Returning patients are sampled from `patient_summary` by readmission and revisit hazards.
   - Electives come from `elective_case` booked earlier, never drawn on the day.
2. **Readmissions (fixes Q8).**
   - After each discharge, schedule a `readmit_check` event at a time drawn from a hazard. The base hazard is multiplied by dx group, acuity, disposition, a `discharged_early` flag, and a scenario multiplier.
   - Readmits arrive mostly via ED.
   - The 30-day readmission target band is in §6.H.4.
3. **ED boarding (fixes N-3).**
   - Admitted ED patients **keep their ED space** until an inpatient bed is assigned. This removes the current release-then-wait behavior at `adt.py:426-430`.
   - ED-full conditions trigger ambulance diversion: a configurable share of ambulance arrivals is rerouted to another facility, logged as an ADT event.
4. **LWBS and abandonment.**
   - A per-hour LWBS hazard for triaged, unroomed patients, increasing with wait (logistic in hours).
   - Elective cases without a bed by `elective_cancel_cutoff_hours` are cancelled (`cancelled_no_bed`) and rebooked 3–21 days later.
   - Inpatient bed requests have no abandonment. They overflow to compatible units after `overflow_threshold_hours`.
5. **Staffed capacity coupling (fixes F-3).**
   - For each department and shift: `staffed_beds = min(open_physical_beds, floor(RN_on_shift × patients_per_RN))`.
   - New bed assignments go only to staffed, clean, unblocked beds.
   - Occupied beds are never evicted.
   - `census > staffed_beds` sets `over_capacity=true` in `capacity_snapshot`.
   - `RN_on_shift` is planned minus callouts plus fills.
6. **Callouts and fills.**
   - Callout probability per planned shift (seasonal, with an absence-wave scenario).
   - Fills are tried in order: float pool (qualified via `employee_qualification`), overtime (acceptance probability, weekly OT cap per employee, hypothetical), agency (lead time, premium), else unfilled.
7. **Discharge.**
   - `medically_ready` is drawn from the LOS model: gamma or lognormal by service line × acuity, documented.
   - Barriers are drawn by disposition. SNF placement has a days-long tail; transport and med rec take hours.
   - Delay is the sum of the barrier resolution critical path, plus order-to-depart lag.
   - **Clinical readiness (`medically_ready_at`) is separate from operational readiness (`discharge_order_at`).**
8. **Turnover.** Discharge → `bed_event: dirty` → `cleaning_request`. The EVS queue has a per-shift EVS staff capacity (hypothetical), with cleaning duration by bed type and isolation. After cleaning: available.
9. **Internal transfers.** ICU patients move to stepdown or medsurg after the ICU LOS component via a `transfer_requested` queue. Transfer bottleneck scenarios cap transfers per shift.

#### 6.H.3 Scenarios

Each kind is a dated window with a `magnitude` and optional targets. Each has a directional test.

| Kind | Effect | Expected response (tested) |
|---|---|---|
| `seasonal_surge` | ×(1+m) ED arrivals | Occupancy ↑, boarding hours ↑, LWBS ↑ |
| `ed_demand_spike` | Short spike at one facility | Diversion events ↑ at that facility |
| `staffing_absence_wave` | Callout probability ×(1+m) | Staffed beds ↓, over-capacity shifts ↑, agency cost ↑ |
| `staffed_capacity_reduction` | Planned RN cut by m | Median boarding ↑, monotonic in m. **p99 boarding stays bounded** because overflow, diversion and LWBS absorb it (N-3). |
| `bed_maintenance_closure` | Close k beds, with `planned_at` days ahead | `bed_closure` rows present before start (known at forecast time) |
| `discharge_delay_increase` | SNF placement time ×(1+m) | Medically-ready-to-discharge ↑, LOS ↑ |
| `turnover_delay` | EVS staffing ×(1−m) | Dirty-bed hours ↑ |
| `transfer_bottleneck` | Transfer cap per shift | ICU boarding ↑ |
| `facility_demand_shift` | Moves demand share between facilities | Per-facility occupancy diverges |
| `staffing_budget_change` | Agency allowance ×(1+m) | Unfilled ↓ or ↑ accordingly |
| `elective_schedule_change` | Elective volume ×(1+m) | Weekday occupancy pattern ↑ |
| `surge_capacity_open` | Opens surge beds when occupancy > x | `bed_event: surge_open`, recovery |
| `resource_shortage_recovery` | Composite: reduction, then ramp back | Metrics return toward baseline after the window |

#### 6.H.4 Calibration targets

Defaults are `hypothetical` until registry-backed. They live in `calibration_targets.yaml`.

| Metric | Band |
|---|---|
| System staffed-bed occupancy (inpatient) | 0.75–0.90 |
| ICU occupancy | 0.75–0.90 |
| Days with any department > 0.95 | ≥ 5% of days |
| ALOS, inpatient | 4–6 days (verify against HCUP; record) |
| 30-day all-cause readmission | 10–18% (verify against HCUP/CMS; record) |
| Median admit-decision to bed (ED boarders) | 1–6 h overall; p90 > 4 h in winter months |
| LWBS share of ED arrivals | 1–5% |
| Elective cancellation for no bed | 0.5–5% |
| Median medically-ready to discharge | 2–12 h, with a SNF tail p90 > 48 h |
| Median bed turnover (dirty to available) | 1–3 h |
| Arrivals truncated by population | **0** (N-2) |

**Calibration formula** (`scripts/calibrate_hospital.py`). By Little's law, mean census `L = λ · W`. For department d with staffed beds `B_d`, target occupancy `ρ_d` and mean occupied time per admission `W_d` (LOS plus boarding share plus discharge delay plus turnover):

```
λ_d = ρ_d · B_d / W_d
```

Sum across d to get facility admissions/day. Divide by the admit share of ED visits (by acuity mix) to get the ED arrival rate. Write `calibrated.yaml` with the formula, inputs and outputs in its header. Then run a 90-day simulation and iterate rates (at most 5 iterations, multiplicative correction) until the bands pass. Record the iterations in `docs/calibration.md`.

### 6.T Behavioral telehealth

#### 6.T.1 Entities

| System | Entity | Class | Pri | Notes |
|---|---|---|---|---|
| intake_system | `patient` | entity | M | state, zip, `timezone`, contact preference (sms/email/phone), language, `preferred_times` (JSON: weekday × daypart), `provider_preferences` (JSON: gender, language) |
| intake_system | `referral` | entity | M | source (self, provider_referral, insurance_directory, partner, campaign), `referral_partner_id`, `campaign_id` (S) |
| intake_system | `intake` | entity | M | Episode: started_at, steps completed, status (in_progress, completed, abandoned), disposition, `completion_at` |
| intake_system | `intake_event` | event | M | step_started, step_completed, abandoned, resumed (status history and abandonment events, SPEC §7A) |
| intake_system | `intake_questionnaire` | entity | M | Presenting concerns (multi), PHQ-9/GAD-7 screener, substance-use flag, service needed, modality preference, age group |
| insurance_system | `payer`, `plan` | reference | M | **15 plans** (F-13), 5–10 payers; plan type (commercial PPO/HMO, Medicaid MCO, Medicare Advantage) |
| insurance_system | `patient_coverage` | entity | M | Effective-dated; mid-year changes (insurance changes); `member_id` |
| insurance_system | `eligibility_request` | event | M | Triggered at intake insurance step and 2 days before each appointment |
| insurance_system | `eligibility_response` | event | M | API-style NDJSON: status (active, inactive, not_found, error_timeout), copay, coinsurance, deductible remaining, `auth_required`, latency_ms |
| insurance_system | `authorization` | entity | M | Prior auth for plan × service rules: requested, approved, denied, expired |
| insurance_system | `plan_coverage_rule` | reference | M | Plan × service: covered, auth_required, visit_limits |
| insurance_system | `fee_schedule` | reference | M | Plan × service_code allowed amounts (**hypothetical**; never Medicare-as-commercial, SPEC §4) |
| credentialing_system | `provider` | snapshot | M | specialty, credential (MD/DO/PMHNP), gender, languages, home state and timezone, `accepting_new_patients`, `employment_status` |
| credentialing_system | `provider_specialty`, `provider_service` | snapshot | M | Many-to-many: services, age populations served, conditions |
| credentialing_system | `state_license` | snapshot | M | `license_id` PK; renewals as new rows; lapses possible |
| credentialing_system | `credentialing_application` | entity | M | Provider × plan: submitted, approved (effective date), denied; 60–120 day lag |
| credentialing_system | `network_participation` | snapshot | M | `participation_id` PK; effective-dated; contract changes |
| credentialing_system | `provider_employment` | entity | M | Offer, onboarding, active, leave, notice_given, departed (employment history) |
| credentialing_system | `provider_capacity` | snapshot | M | Weekly cap, new-patient quota, panel cap (workload limits) |
| scheduling_system | `schedule_template` | snapshot | M | Provider × weekday × local start/end × visit types; `template_id` |
| scheduling_system | `time_off` | entity | M | Planned (published ahead) and unplanned (sick, short notice) |
| scheduling_system | `slot` | entity | M | Published on a rolling horizon (default 8 weeks) from templates, minus time off, **sized to capacity**. ID per ADR-009. |
| scheduling_system | `slot_event` | event | M | published, held, booked, released, blocked, expired (unused at slot time). Fixes F-5 and gives point-in-time availability. |
| scheduling_system | `scheduling_request` | entity | M | New-patient or follow-up; `requested_window` (earliest, latest), `continuity_provider_id` |
| scheduling_system | `routing_decision` | event | M | decision_id, request_id, `evaluated_at`, `policy_version`, candidate_count, reason codes for zero candidates |
| scheduling_system | `routing_candidate` | event | M | Top-K (default 10) eligible (slot, provider) pairs per decision, with **raw** attributes only: wait_hours, preference-match flags, same_provider flag, provider load at the time. **No scores.** Plus counts of filtered candidates per hard-constraint reason. |
| scheduling_system | `appointment_offer` | entity | M | offer_id, decision_id, slot_id, offered_at, channel, response (accepted, declined, expired), responded_at, decline_reason |
| scheduling_system | `waitlist_entry` | entity | M | entered_at, desired window, exit_at, exit_reason (booked, abandoned, timeout, ineligible) |
| scheduling_system | `outreach_event` | event | M | Reminder 48 h and 2 h, waitlist callback, re-engagement, confirmation; delivered and responded |
| scheduling_system | `appointment` | entity | M | visit_type (new_eval 60 min, follow_up 30 min, therapy 50 min), modality, status, `reschedule_count`, `reschedule_of_appointment_id`, patient and provider timezones |
| scheduling_system | `appointment_event` | event | M | Replaces `appointment_status_history`: scheduled, confirmed, rescheduled, cancelled_patient, cancelled_provider, late_cancel, checked_in, completed, no_show |
| ehr_system | `encounter` | entity | M | From completed appointments only |
| ehr_system | `diagnosis` | event | M | Simplified F-codes mapped from concerns (documented as non-clinical) |
| ehr_system | `assessment` | event | M | PHQ-9 / GAD-7 longitudinal; trajectory from a latent severity and response rate (latent output) |
| ehr_system | `medication_order` | event | M | Simplified medication classes for medication management (no dosing guidance) |
| ehr_system | `treatment_plan` | entity | M | Modality, cadence, goals (coded) |
| ehr_system | `follow_up_recommendation` | event | M | Interval in weeks; **drives the next scheduling_request** |
| revenue_system | `claim` | entity | M | Status lifecycle (ADR-008) |
| revenue_system | `claim_line` | entity | M | 1–2 lines: E/M plus psychotherapy add-on where applicable, eval code, therapy code (illustrative CPT usage; verify and document) |
| revenue_system | `claim_event` | event | M | `claim_event_id` PK: submitted, clearinghouse_accepted, clearinghouse_rejected, adjudicated, denied, corrected, resubmitted, paid, partially_paid, adjusted, appealed (S), written_off |
| revenue_system | `remittance` | event | M | 835-flavored: remit_id, payer, check or EFT, paid_at; `remittance_line` with CARC-like codes |
| revenue_system | `remittance_line` | event | M | claim_id, paid, adjustment group (CO/PR/OA), reason code (illustrative: CO-45, PR-1/2/3, CO-197, CO-27, CO-16, CO-18, CO-29, CO-50; **verify against the X12 CARC list and record**) |
| revenue_system | `patient_statement`, `patient_payment` | event | M | Patient responsibility collection (partial) |
| revenue_system | `refund` | event | M | Overpayment recoupment and patient credit refunds |
| revenue_system | `write_off` | event | M | Timely filing, small-balance, bad debt |
| marketing_system | `channel`, `campaign`, `campaign_spend_daily`, `acquisition_event` | ref/event | S | Attribution to `referral.campaign_id` |

#### 6.T.2 Patient journey

```mermaid
stateDiagram-v2
  [*] --> Referred
  Referred --> IntakeStarted
  IntakeStarted --> IntakeAbandoned: step hazard (form length, weekend, eligibility error)
  IntakeStarted --> EligibilityChecked: API request/response
  EligibilityChecked --> IntakeAbandoned: inactive / not_found (some retry)
  EligibilityChecked --> IntakeCompleted
  IntakeCompleted --> Routed: routing_decision (policy_version)
  Routed --> Offered: ≥1 candidate → offer(s)
  Routed --> Waitlisted: 0 candidates or all declined
  Waitlisted --> Routed: daily re-evaluation / outreach on new availability
  Waitlisted --> LostToFollowUp: abandon hazard / timeout
  Offered --> Booked: accept (latent acceptance model)
  Offered --> Routed: decline/expire → next offer
  Booked --> Rescheduled: patient/provider initiated
  Rescheduled --> Booked
  Booked --> Cancelled
  Booked --> NoShow
  Booked --> Completed
  Completed --> FollowUpRequested: follow_up_recommendation
  FollowUpRequested --> Routed: continuity preference (same provider first)
  Completed --> Discharged: treatment goals met / attrition
  NoShow --> Routed: re-engagement outreach (prob)
  NoShow --> LostToFollowUp
```

Key rules:

1. **Demand.**
   - Daily new referrals per state are Poisson: `base_rate[state] × monthly × weekday × campaign × scenario`.
   - State demand and supply differences are configured so at least one state is supply-constrained and one is slack (§6.T.4).
   - Warm-start panel per D-2.
2. **Hard eligibility** (SPEC §9). Evaluated at `evaluated_at` using effective-dated rows only. No future knowledge.
   - License active in the patient's state.
   - Network participation active for the patient's plan.
   - Coverage active, from the latest eligibility response.
   - Service within `provider_service` scope; age population served.
   - `accepting_new_patients` (new-patient requests only).
   - Slot open, with weekly cap and new-patient quota not exceeded.
   - Auth present if required, otherwise the request enters `authorization` and waits.

   Reason counts are recorded in `routing_decision`.
3. **Routing policy** (the simulated operational system, not a recommender product).
   - `policy_version=v1`: earliest feasible slot, tie-broken by preference match, then provider load.
   - The scenario `routing_policy_change` switches to v2 (continuity- and preference-weighted) on a date.
   - Policy parameters are written to `ground_truth/latent/routing_policy`.
   - Candidates are logged as raw attributes (top-K) for downstream counterfactual work, without scores (SPEC §9).
4. **Acceptance and attendance** (latent, ground truth only).
   - Acceptance probability depends on wait days, preference match, modality and same-provider status.
   - No-show propensity per patient (keyed), modulated by lead time, prior no-shows, reminder delivery and modality.
   - Cancellation lead-time distribution.
   - Provider-initiated cancellations from unplanned time off trigger reschedule offers.
5. **Cadence and attrition.**
   - Follow-up intervals by treatment plan (med management 4–8 weeks; therapy 1–2 weeks).
   - Dropout hazard after each visit, higher after a no-show.
   - Assessments trend with latent response.
6. **Provider lifecycle.**
   - Hires per month by state need (scenario `provider_onboarding_wave`).
   - Credentialing lag per plan; license applications for new states.
   - Ramp-up: new-patient quota grows over 8 weeks.
   - Departures: notice period, then panel reassignment. Each reassigned patient is a continuity break, logged.
   - License renewals with a lapse probability (scenario `license_lapse`).
7. **Payer changes.** Contract terminations and additions are effective-dated network rows (scenario `payer_contract_change`). Patients mid-episode become out of network, so either a self-pay decision or a re-route.
8. **Claims.**
   - Charge lag, then claim submitted. Clearinghouse edits come first (front-end rejections for missing info).
   - Payer adjudication lag varies by payer.
   - Denial probability by **plan × service × auth_present × eligibility_verified_within_7d × coverage_active_on_DOS**. The `claim_denial_rates` table is populated for all 15 plans (hypothetical) so variation is real.
   - Corrections and resubmissions.
   - Partial payments by fee schedule, with patient responsibility from the eligibility response.
   - Remits are batched weekly per payer.
   - Timely-filing write-offs; refunds.
   - Claims stay open across days, held in state.

#### 6.T.3 Scenarios

| Kind | Effect | Expected response |
|---|---|---|
| `demand_surge` (state) | Referrals ×(1+m) | Waitlist ↑, wait days ↑ in that state |
| `provider_shortage` | Departures of m share (dated) | Utilization ↑ for the rest, continuity breaks ↑ |
| `provider_onboarding_wave` | Hires | Waitlist ↓ after credentialing lag (not immediately) |
| `payer_contract_change` | Network terminate or add | `not_in_network` reasons ↑, re-routes |
| `license_lapse` | Renewal failure | `not_licensed_in_state` reasons ↑ in that state |
| `routing_policy_change` | v1 → v2 | `policy_version` switches; continuity share ↑ |
| `denial_rule_change` | Payer auth rule tightens | Denials CO-197 ↑ for that plan |
| `eligibility_api_outage` | Error-timeout rate ↑ for a window | Intake abandonment ↑, later denials ↑ |
| `marketing_campaign` (S) | Referrals from channel ↑ | Attribution in `referral.campaign_id` |

#### 6.T.4 Calibration targets (hypothetical until registry-backed)

| Metric | Band |
|---|---|
| Overall provider utilization (booked ÷ published unblocked slots) | 0.70–0.90 |
| State spread | ≥ 1 state ≥ 0.95 with growing waitlist; ≥ 1 state ≤ 0.60 |
| Median days from completed intake to first appointment | 3–21 overall; state medians differ by ≥ 2× |
| No-show rate | 8–20% |
| Cancellation rate (all) | 10–20% |
| Engaged patients with ≥ 3 appointments in 12 months | ≥ 30% |
| Follow-ups with the same provider (baseline policy) | ≥ 70% |
| First-pass denial rate | 5–15% overall; max-plan ÷ min-plan ≥ 2× |
| Intake abandonment | 15–35%, varying by referral source |

Calibration script: `scripts/calibrate_telehealth.py`. Required weekly visits = active panel × visits/week (by cadence mix) + new-patient evals. Solve for `initial_panel_size` and per-state referral rates to hit the utilization band given published capacity. Iterate over a 120-day simulation (at most 5 rounds).

---

## 7. Module layout after this work

```
common/
  config/        models.py (ProjectRunConfig, ScenarioSpec base), assumptions.py, loader.py, identity.py
  contract/      columns.py (§5.2), batch.py (control record), layout.py (§5.1), classes.py (§5.3)
  engine/        engine.py (Engine, Ctx, run_day), state.py (SimState tables), checkpoint.py (ADR-004),
                 runner.py (init/advance/rebuild loops), clock.py (business day, cutoffs, tz helpers)
  simulation/    kernel.py (EventCalendar), rng.py (+keyed), state_machine.py, seasonality.py, queues.py
  exporters/     batch_writer.py (native+parquet, atomic), frames.py (typed frames from catalog), storage.py (local|fsspec)
  defects/       injector.py (per-batch, stateful), types/*.py (one module per defect type), manifest.py
  validation/    checks.py (existing+new), catalog_checks.py, invariants.py, leakage.py, reconcile.py,
                 statistical.py, consumer_emulation.py (DuckDB), report.py
  docs/          generate.py (dictionary, ERD, lifecycles, assumptions, registry pages)
  reference/     registry.py (SourceRegistry), loader.py, synthea.py (runner + matcher + importer)
projects/<p>/
  catalog.py  config/{default.yaml,assumptions.yaml,calibration_targets.yaml,calibrated.yaml}
  run.yaml   model/{entities.py,lifecycles.py,handlers_*.py,hooks.py,scenarios.py}
  source_systems/<system>.py   # adapters: state/emissions → catalog-shaped records, native-format quirks
  tests/
scripts/  shd.py  calibrate_hospital.py  calibrate_telehealth.py  bench.py
docs/     (see §10)
```

`projects/*/pipeline.py`, `simulation/`, `generators/` are replaced and deleted once their tests are migrated (rule 0.2.6). Reuse their logic where it still fits: the effective-date checks, `PatientArrival` pre-draw idea, person generator and seasonality.

---

## 8. Milestones and work items (dependency order)

Each work item lists its **acceptance criteria (AC)**. The end of each milestone requires all tests green, `ruff check` and `ruff format --check` clean, and an execution-log entry.

### M0: Hygiene and baseline (independent of design)

| WI | Task | AC |
|---|---|---|
| M0-1 | `uv run ruff format .` (CO-11) | `ruff format --check` passes |
| M0-2 | Ruff `select = ["E","F","W","I","B","UP","SIM","RUF","DTZ"]`; add `mypy` dev dependency with config (strict on new `common/engine`, `common/simulation/kernel.py`, `common/contract`) (CO-5) | Lint passes (fix or targeted `noqa` with reason); mypy passes on the strict modules once they exist |
| M0-3 | Move duplicated pipeline helpers to `common/exporters/frames.py` and `common/config/identity.py` (CO-1) | No duplicated function bodies across projects (grep test) |
| M0-4 | Fix defect manifest schema drift (CO-2) as an interim measure; superseded by §5.6.3 in M5 | Empty and non-empty runs write identical column sets and types |
| M0-5 | Scenario `kind` validated by per-project enum (CO-3) | An unknown kind raises `ValidationError` (test) |
| M0-6 | Baseline benchmark of the current code at 100/10k, 200/20k, 400/40k (telehealth) and default (hospital), recorded in `docs/benchmarks.md` "before" | Numbers recorded |
| M0-7 | Create `docs/plans/execution-log.md`, `docs/plans/test-migration.md`, and `docs/adr/0001…0014` by splitting §4 of this plan | Files exist |

### M1: Catalog as contract

| WI | Task | AC |
|---|---|---|
| M1-1 | Extend `FieldSpec`/`DatasetSpec` (ADR-010). Write `projects/<p>/catalog.py` with **every** entity in §6, with `status` set. Add PKs everywhere (F-7). | Catalog-lint test: every dataset has grain, `load_class`, `business_purpose`, PK; every field has a description; every FK resolves; every timestamp has `ts_role` |
| M1-2 | Standard columns (§5.2) injected by catalog class: helper `with_contract_columns(spec)` | Test: for each class, the derived schema contains exactly the required standard columns |
| M1-3 | ID conventions (ADR-009): helpers `IdAllocator(counter_name, prefix, width=8)` and `slot_id(provider_id, start_utc)` (F-8, F-9) | Tests: allocation deterministic, width respected, slot IDs stable under horizon extension |
| M1-4 | Catalog-driven validation (`catalog_checks.py`): PK, unique keys, required, dtype, domain, FK. Delete hand-written `ri_checks` lists. | Existing RI coverage reproduced (map old checks to new in `test-migration.md`) |
| M1-5 | `shd docs` generator v1: data dictionary and Mermaid ERD per project from the catalog | `shd docs --check` passes in CI test |

### M2: Engine core (common)

| WI | Task | AC |
|---|---|---|
| M2-1 | `kernel.py` EventCalendar (ADR-002) with priority classes, cancel tombstones, `to_frame`/`from_frame` | Property tests: pop order is total; round-trip preserves order; cancel is honored after round-trip |
| M2-2 | `engine.py` Engine/Ctx/run_day with day-start/day-end hooks and `emit` collecting typed emissions per entity | Toy project (in `tests/engine_toy/`): queue with 2 servers over 30 days runs and emits events |
| M2-3 | `RNGManager.keyed` (ADR-003) plus a grep test banning `.stream(` in engine/model code (CO-10) | Tests: same key gives same draws across processes; different keys give independent streams |
| M2-4 | `SimState` tables and `checkpoint.py` (ADR-004): atomic write, CURRENT pointer, retention, guards | Kill-test: simulated crash mid-write leaves CURRENT on the previous checkpoint; resume works |
| M2-5 | `batch_writer.py`, `layout.py`, control records (§5.1, §5.4): native and Parquet, atomic, control-last; content hash = SHA-256 over canonical sorted rows | Test: re-writing the same batch yields identical `content_hash`; control written last |
| M2-6 | `runner.py`: `init`, `advance --through` (catch-up), `rebuild --from` (identity assertion), `status` | Toy project: **determinism harness passes** (§9.2) |
| M2-7 | `ProjectRunConfig` (ADR-011) and `scripts/shd.py` CLI (CO-4) | `uv run python -m scripts.shd --help` lists commands; toy project runs end to end via CLI |
| M2-8 | Storage abstraction (`storage.py`): local; fsspec when the URL scheme ≠ file (S, D-7) | Local tests pass; S3 path covered by an fsspec `memory://` test |

### M3: Hospital on the engine

| WI | Task | AC |
|---|---|---|
| M3-1 | Org, beds, compatibility, cost centers, service lines, reference tables; day-0 batch | Day-0 batch validates; ≥ 15 departments across 3 facilities, about 500 physical beds |
| M3-2 | Population and demand: on-demand patient creation; revisits and readmission hazard (N-2, F-2) | No truncation warning, ever (test asserts `pytest.warns` not raised); readmission band met in the 180-day test run |
| M3-3 | ED flow: registration, triage (ESI/acuity exported), ED space queue, LWBS hazard, treat-and-release vs admit decision, **boarding holds ED space**, diversion (N-3) | Invariants §9.3; median boarding > 0 at baseline; LWBS in band |
| M3-4 | Inpatient flow: bed_request queue, compatible staffed-bed assignment, overflow threshold, internal transfers, A11/A13 natural corrections at low rate | No bed double occupancy; no patient in 2 beds; queue rather than impossible assignment |
| M3-5 | Discharge coordination: plan, EDD revisions, medically_ready vs order, barriers, post-acute referrals, care coordination events | Medically-ready-to-discharge band; barrier mix by disposition |
| M3-6 | Workforce: employees, qualifications, templates, 4-week published schedules, callouts, fills (float, OT, agency), attendance events; staffed-bed computation feeding assignment (F-3) | Staffing invariants §9.3; `capacity_snapshot` consistent with state at each boundary (recompute test) |
| M3-7 | Bed lifecycle and EVS: bed_event, cleaning_request, turnover queue | A bed is never assigned while dirty or cleaning (invariant) |
| M3-8 | Electives and ambulatory: elective_case booking ahead (planned `published_at`), cancellation for no bed, rebooking; ambulatory referral and appointments (S) | Electives known ≥ 7 days ahead (leakage-safe); cancellation band |
| M3-9 | Scenarios §6.H.3 with directional tests; staffing sweep {0, .1, .2, .3, .5} shows monotonic median boarding and bounded p99 (N-3) | Scenario tests pass |
| M3-10 | Finance: staffing_cost (regular, OT, agency), encounter_charge, department_budget, GL (S), agency invoices (S); accounting rules documented and checked | Reconciliation: Σ staffing_cost ties to attendance hours × rates (exactly, to the cent) |
| M3-11 | Calibration script and `calibrated.yaml` (§6.H.4); iterate until bands pass | All §6.H.4 bands pass on a 365-day run; `docs/calibration.md` written |

### M4: Telehealth on the engine

| WI | Task | AC |
|---|---|---|
| M4-1 | Payers (5–10), **15 plans**, coverage rules, fee schedule, denial-rate table for all plans (F-13) | Reference batch validates |
| M4-2 | Providers, services, licenses (with renewals), credentialing applications, network participation, employment lifecycle; per-state time zones (F-6) | Effective-dating invariants; timezone DST test |
| M4-3 | Patients, referrals, intake episodes and events, questionnaires, eligibility request/response API, authorizations; warm-start panel (D-2) | Funnel friction present (abandonment by step and source); eligibility errors cause measurable abandonment |
| M4-4 | Scheduling: templates, time off (planned and unplanned), rolling slot publication sized to capacity, `slot_event`, routing_decision and candidates (top-K, raw attributes), offers, waitlist, outreach, appointment and appointment_event with reschedules and continuity (N-1, F-4, F-5, CO-8) | Invariants §9.3; perf budget §9.6 met; slot point-in-time reconstruction test (§9.5) |
| M4-5 | Attendance and latent models (acceptance, no-show, cancellation lead time) written to `ground_truth/latent` | Latent outputs exist and are never in landing (leakage test) |
| M4-6 | Clinical: encounter, diagnosis, assessments (longitudinal), medication_order, treatment_plan, follow_up_recommendation driving follow-up requests | ≥ 30% engaged patients with ≥ 3 visits; PHQ-9 trajectories vary by latent response |
| M4-7 | Revenue cycle per §6.T.2 rule 8: claims, lines, events, remits and lines, patient statements and payments, refunds, write-offs; accounting rules documented | Reconciliation: for every claim, charge = paid + patient_resp + contractual_adj + write_off + open_balance (to the cent) |
| M4-8 | Scenarios §6.T.3 with directional tests | Pass |
| M4-9 | Marketing (S, D-8) | Attribution joins resolve |
| M4-10 | Calibration script and bands §6.T.4 (N-4) | All bands pass on a 365-day run |

### M5: Source-system adapters and defects

| WI | Task | AC |
|---|---|---|
| M5-1 | Adapters per source system (§5.1.2): native-format writers, NDJSON nesting for eligibility, CSV quoting, HL7-ish codes | Each native file parses back with Polars/DuckDB to the catalog schema (before defects) |
| M5-2 | All 13 defect types (§5.6.1) as modules with a common interface; stateful deferral queue in the checkpoint (N-5, CO-9, F-11) | Per-type unit tests; telehealth `late_arriving` > 0; cross-batch `out_of_order` creates real inversions |
| M5-3 | Manifest §5.6.3, always written | Schema identical for empty and non-empty batches |
| M5-4 | Defect reconciliation (`reconcile.py`): every landing validation finding maps to a manifest row; ground-truth validation has 0 errors | Test with defects on: unexplained findings = 0 |
| M5-5 | Schema drift schedule, partial batches, and replays reflected in control records | Control records show `schema_version` bumps, `status=partial|replay` |
| M5-6 | (C, D-6) Per-system ID namespaces plus `mpi_crosswalk` | Optional |

### M6: Reference data, calibration registry, Synthea

| WI | Task | AC |
|---|---|---|
| M6-1 | `reference_data/registry.yaml` using `SourceRegistry`. One entry per SPEC §4 source with: access, license, redistribution, format, coverage, temporal coverage, records vs statistics, suitability per project, `retrieved_at`, version, URL, `used_for`. Fill what you can verify; mark the rest `unverified`. | Registry-lint test; docs page generated |
| M6-2 | Assumption sidecars for both projects (ADR-014) | Config-walk test: 100% leaf coverage |
| M6-3 | Optional calibration inputs: small public summary tables where licensing allows (e.g. Census ACS state population shares, BLS OEWS wages for RN/CNA, CMS hospital-characteristic counts). Download scripts go in `scripts/reference/`. Downloads are gitignored; derived YAML with provenance is committed. | Each derived value tagged `empirical`/`derived` only with a registry `source_id` |
| M6-4 | Synthea integration (ADR-013): runner, pinned version, matcher, importer, fallback; tiny fixture | Tests pass without Java; with a jar (manual), `external_history` rows appear only before first contact |

### M7: Documentation, Docker, operations

| WI | Task | AC |
|---|---|---|
| M7-1 | Docs set §10; `mkdocs.yml` (S) | `shd docs --check` passes; all §10 pages exist |
| M7-2 | README rewrite (status, quickstart, CLI, layout, contract summary, links) | No stale "TBD" for delivered phases |
| M7-3 | Dockerfile: real entrypoint `shd`; optional `WITH_SYNTHEA`; non-root; pinned base image | `docker build` command documented; run documented (execute only if Docker is available; log the result) |
| M7-4 | Operations runbook and reference GitHub Actions workflow (`docs/operations.md` plus `ops/github-actions/daily-advance.yml` as an example, **not** in `.github/workflows/`, so nothing runs unasked) | File exists; YAML valid |
| M7-5 | `shd report` → generated `outputs/<p>/HANDOFF.md`. Every claim is computed (§9.8). Delete the hand-written `outputs/HANDOFF.md` only after the generated one exists; list it in the final report rather than deleting it if unsure. | No claim without a computed metric |

### M8: Final verification

| WI | Task | AC |
|---|---|---|
| M8-1 | Full bootstrap: hospital from 2024-12-01 and telehealth from 2025-12-01, through yesterday. Then **three** consecutive `advance --through` runs simulating three daily cron invocations (`--through` = D+1, D+2, D+3 using explicit dates). | Each run idempotent; content hashes stable under `rebuild --from D-10` |
| M8-2 | All verification suites §9 | Pass |
| M8-3 | Benchmarks §9.6 "after"; compare to M0-6 | Budgets met (or recorded as a deviation) |
| M8-4 | Final report (§12) | Written in the execution log |

**Parallelizable.** M3 and M4 are independent after M2 (and M1-1 for their catalogs). M6-1 and M6-2 can run alongside M3 and M4. M5 needs one project on the engine to integrate against, but defect modules can be unit-built after M2.

---

## 9. Verification strategy

### 9.1 Test tiers

- **Unit:** kernel, RNG, IDs, writers, defect types, state machines.
- **Model:** per-project handler tests on tiny configs (5–20 entities, 14–60 days).
- **Integration:** 60–180-day runs on small configs with all invariants.
- **Slow** (marked `@pytest.mark.slow`, excluded by default): full-scale calibration and benchmark runs. The default `uv run pytest -q` must finish in < 3 minutes.

### 9.2 Determinism harness (ADR-001)

`tests/engine/test_determinism.py`, parametrized per project and on the toy project:

1. Run A: `init` + `advance` 45 days in one process, checkpoint `every_days` = ∞ (memory only), defects on.
2. Run B: same config, with `checkpoint.every_days=1`, `retain_daily` unlimited (so step 4 can restore day 19), and **each day in a fresh subprocess** (`python -m scripts.shd advance --through <day>`).
3. Assert equal `content_hash` for every (entity, batch, delivery), in landing, ground truth, latent and defects.
4. Run C: `rebuild --from day 20` on B. It asserts identical hashes for days 20–45.
5. Seed sensitivity: seed+1 must change at least 90% of event-table content hashes (proves the seed matters).

### 9.3 Business-process invariants (on ground truth; SPEC §26)

**Hospital**

- No bed has two overlapping `bed_assignment`s. No patient holds two concurrent inpatient beds.
- Every `admitted` has a prior `registered` (or elective day). Every `discharged` follows `admitted`. ED boarders hold exactly one ED space.
- A bed is never assigned while dirty, cleaning, blocked or unstaffed.
- Bed requests are assigned FIFO within priority class (allowing documented overflow).
- Employees are never double-shifted. Float assignments are only to qualified unit types. OT respects weekly caps.
- `capacity_snapshot` equals recomputation from events at that instant.
- Discharge releases occupancy within the turnover rules.
- Finance ties out to attendance hours × rates.

**Telehealth**

- No provider double-booked.
- Every booked appointment satisfies all hard constraints evaluated at booking time.
- Every encounter has a completed appointment. Every claim references a billable encounter.
- Payments follow adjudication. Claim balance equation holds.
- Slot status changes only via `slot_event`, and the reconstructed state matches the entity.
- Each waitlist entry exits at most once. Offers reference slots that were open at `offered_at`.

**Both**

- Status transitions are legal per ADR-008 machines.
- Effective-date ranges are valid.
- No timestamp is before entity creation.

### 9.4 Leakage tests (SPEC §15, §20)

- For every landing row in the batch for D: all `occurred`, `recorded`, `source_*` and `extracted` timestamps ≤ cutoff(D). `scheduled`/`planned` fields may be in the future, but only on rows whose `published_at`/`source_created_at` ≤ cutoff(D).
- No landing table contains any `latent` field or `ground_truth`-only entity (catalog-tagged).
- Forecast-feature availability: the elective schedule, planned shifts and bed closures for date X must appear in batches ≤ X−k, where k is configured lead time.

### 9.5 Point-in-time reconstruction

- **Telehealth:** from `slot` and `slot_event` up to time t, reconstruct the open-slot set. It must equal the engine's internal availability at t, sampled at 20 random instants. This proves past routing decisions can be reconstructed (SPEC §7D).
- **Hospital:** census and occupancy by department at 20 random instants, reconstructed from `adt_event` and `bed_event`, must equal engine state.

### 9.6 Performance budgets (laptop-class; recorded in `docs/benchmarks.md`)

| Run | Budget |
|---|---|
| Hospital default bootstrap (24 mo) | ≤ 10 min |
| Telehealth default bootstrap (12 mo plus warm start) | ≤ 5 min |
| Daily `advance` per project | ≤ 10 s |
| Telehealth scaling 100/10k → 200/20k → 400/40k | Each doubling ≤ 2.5× time (fixes N-1's ~4×) |
| Checkpoint size | ≤ 200 MB per project |

### 9.7 Consumer emulation (proves the landing contract)

`common/validation/consumer_emulation.py` uses DuckDB to apply the documented downstream recipe to landing batches **in delivery order**:

- **Event tables:** append; dedupe by PK, keeping the lowest `_delivery_seq` with a valid control record.
- **Entity tables:** merge by PK, ordered by `source_updated_at, _extracted_at, _delivery_seq`; honor `_op='D'`.
- **Snapshots:** SCD2 build.
- **Control:** ignore deliveries without control records; treat `status=replay` as duplicates.

Then compare the result to `shd truth --as-of <last day>`.

- **Defects off:** exact equality for all entities. MUST.
- **Defects on:** equality after excluding manifest-listed rows and cells. Remaining differences must be 0. SHOULD; report the counts.

### 9.8 Business-question coverage (generated report)

`validation/business_questions/<project>/qNN.sql`: one DuckDB query per SPEC §6 and §12 question, over landing data (with the documented cleaning recipe) or ground truth as noted. `shd report` runs them and writes `HANDOFF.md` with results and the pass criterion.

| Project | Q | Pass criterion (non-trivial signal) |
|---|---|---|
| T | 1 Demand vs capacity by state | Utilization spread per §6.T.4 |
| T | 2 Funnel friction | Abandonment varies by step and by source (χ² p < 0.01 on ground truth) |
| T | 3 Scheduling delay factors | Wait days differ by state, plan and service |
| T | 4 License and network limits | Non-zero `not_licensed`/`not_in_network` reason counts that vary by state and plan |
| T | 5 Under- and over-utilized providers | Provider utilization IQR ≥ 0.15 |
| T | 6 Cancel, no-show and attrition factors | No-show rate differs by lead-time bucket and prior no-show |
| T | 7 Matching and continuity | Continuity share differs by policy_version |
| T | 8 Denials by plan and service | Max ÷ min plan first-pass denial ≥ 2× |
| T | 9 Delayed or reduced reimbursement | Days-to-pay and paid ÷ allowed vary by payer |
| T | 10 Algorithmic matching | Candidates and offers allow constructing request × slot × evaluated_at pairs for ≥ 95% of decisions |
| H | 1 Bottlenecks | Boarding hours > 0 with identifiable peak departments and hours |
| H | 2 Capacity pressure | Department-days > 0.95 exist |
| H | 3 7–30 day volumes | Daily arrivals series complete (no truncation), seasonality visible |
| H | 4 Demand vs staffing | Over-capacity shifts exist and correlate with callouts |
| H | 5 Prolonged stays | LOS tail associated with barrier types |
| H | 6 Discharge and transfer delays | Barrier resolution and transfer waits measurable |
| H | 7 Under- and over-used facilities | Facility occupancy spread ≥ 0.10 |
| H | 8 Readmissions | 30-day rate in band; varies by department |
| H | 9 Cost of inefficiency | OT and agency cost rises with over-capacity shifts |
| H | 10 Staffed-bed allocation inputs | Requirements, qualifications, float pool and budgets all present for every unit |
| H | 11 Governed metrics | Keys and timestamps consistent across systems (FK resolution across systems = 100% on ground truth) |

### 9.9 Statistical validation

- Calibration bands (§6.H.4, §6.T.4) are checked at `--full`.
- Scenario directional tests (§6.H.3, §6.T.3).
- Reproducibility: same seed gives the same summary statistics.
- Comparison to public benchmarks only where the registry holds a verified value.

---

## 10. Documentation deliverables (SPEC §27)

Generated pages are produced by `shd docs`. `--check` keeps them in sync.

| Path | Content | Generated? |
|---|---|---|
| `README.md` | Overview, status table, quickstart, CLI, layout, links | No |
| `docs/architecture.md` | Engine, kernel, state, batches, ground truth, defects (diagrams) | No |
| `docs/adr/0001…0014-*.md` | ADRs from §4 | No |
| `docs/landing-contract.md` | §5 written as the **consumer guide**: layout, standard columns, classes, control semantics, replay and partial handling, dbt recipes (incremental filter with lookback on `_extracted_at`, dedupe and merge ordering, snapshots, freshness via `_extracted_at`), sample DuckDB SQL | No |
| `docs/time-model.md` | ADR-005 with DST, midnight and late-data examples | No |
| `docs/defects.md` | §5.6 plus the natural-vs-injected table and manifest usage | No |
| `docs/validation.md` | §9 methodology | No |
| `docs/calibration.md` | Formulas, iterations, bands, provenance status | Partly |
| `docs/source-registry.md` | From `reference_data/registry.yaml` | Yes |
| `docs/assumptions/<p>.md` | From the assumption sidecars, grouped by tag | Yes |
| `docs/data-dictionary/<p>.md` | Every entity with system, purpose, grain, fields, types, PK, FK, nullability, domains, `ts_role`, update behavior, known imperfections, downstream uses | Yes |
| `docs/erd/<p>.md` | Mermaid `erDiagram` per source system plus a cross-system view | Yes |
| `docs/processes/<p>.md` | Business processes plus lifecycle state diagrams from ADR-008 machines | Partly |
| `docs/examples/<p>.md` | 3 sample rows per entity from a small seeded run | Yes |
| `docs/configuration.md` | `run.yaml` and model config reference | Partly |
| `docs/operations.md` | Runbook (§11) | No |
| `docs/business-questions.md` | §9.8 mapping plus how to run the queries | No |
| `docs/limitations.md` | Known limitations and future work (clinical simplification, hypothetical rates, timezone simplifications, D-6) | No |
| `docs/benchmarks.md` | Before and after numbers | No |

---

## 11. Operations: delivering daily data to the downstream user

### 11.1 Daily job (any scheduler: cron, GitHub Actions, Dagster)

```bash
uv run python -m scripts.shd advance --run projects/behavioral_telehealth/run.yaml --through yesterday
uv run python -m scripts.shd validate --run projects/behavioral_telehealth/run.yaml --batch yesterday
uv run python -m scripts.shd report --run projects/behavioral_telehealth/run.yaml
```

- **Catch-up loop.** Missed runs self-heal: `--through yesterday` processes every missing day in order, one batch per day.
- **Idempotency.** Re-running a completed day is a no-op. `rebuild --from` re-emits identical content for re-delivery.
- **Storage separation** (with an S3 sink, D-7):

  | Prefix | Readers |
  |---|---|
  | `s3://<bucket>/landing/<project>/…` | dlt or Databricks ingestion only |
  | `s3://<bucket-truth>/<project>/{ground_truth,latent,defects}` | Validation jobs only; no grant to ingestion or BI roles (SPEC §20) |
  | `s3://<bucket-state>/<project>/state/` | The generator only |

- **State persistence on ephemeral CI runners.** Sync `state/` down before `advance` and up after. Serialize runs: use a concurrency group, because one writer per project is the rule.

### 11.2 What the downstream (dbt) side does

Documented only; not built here (SPEC §29).

- Ingest each delivery once its control record appears.
- Incremental filter: `_extracted_at > (select max(_extracted_at) from {{ this }}) - interval '<lookback>'`. The lookback must be ≥ `late_arriving` max days (7) + 1.
- Entity merge ordering: `source_updated_at desc, _extracted_at desc, _delivery_seq desc`.
- Snapshots for the snapshot class.
- Source freshness on `_extracted_at`.

---

## 12. Definition of done and final report

**Done when all of these hold:**

1. All M0–M8 MUST items pass their AC. SHOULD and COULD items are either done or listed as deferred with a reason.
2. `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .` and `mypy` (strict modules) all pass. Slow suite results are logged.
3. The determinism harness, leakage, point-in-time reconstruction, consumer emulation (defects off: exact) and business-question coverage all pass for **both** projects.
4. Both projects bootstrapped through yesterday plus 3 incremental days, with control records, manifests, validation reports and a generated HANDOFF.
5. The docs set is complete and `shd docs --check` passes.
6. No `TODO(calibrate)` item is described as empirical anywhere.

**Final report** (appended to `docs/plans/execution-log.md`):

- Commands run and their results.
- AC table per WI.
- Deviations from this plan, with reasons.
- Open stop-and-ask questions.
- Benchmark before and after.
- Calibration outcomes.
- Legacy paths the owner may delete:
  - `outputs/*/{source,ground_truth,defects,manifests}` (old layout)
  - `outputs/smoke/`
  - `outputs/HANDOFF.md`
- Owner follow-ups, e.g. enabling the GitHub Actions example and choosing S3 buckets.

---

## 13. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Scope is very large for one pass | Strict MUST/SHOULD/COULD triage; milestone ACs; M3 and M4 are parallelizable; COULD items are explicitly droppable |
| Engine redesign churns every test | `test-migration.md` mapping; build the toy project first (M2) so engine semantics are proven before the domain ports |
| Calibration doesn't converge | Bounded iterations; widen bands only with a logged rationale; never fake metrics. The report states actual values. |
| Same-timestamp tie bugs break determinism | Total order `(at_us, priority, seq)`; harness with per-day subprocesses catches it early (M2-6) |
| Checkpoint bloat | State holds only open items plus rolling summaries; size budget §9.6; retention policy |
| Defects make consumer emulation non-comparable | Exactness required for defects-off only; defects-on reports residuals via the manifest |
| False provenance creep | Registry-lint plus the rule that `empirical` requires a `source_id`; final DoD item 6 |
| Time-zone errors | ADR-005, UTC everywhere internally, DST tests per project, DuckDB `SET TimeZone='UTC'` |

---

## 14. Spec traceability

| SPEC § | Covered by |
|---|---|
| §2 philosophy and principles | ADR-001/002/006/007, §6 behavior models |
| §3 tech stack | D-4 (SimPy removed with rationale), F-14, ADR-013 (Synthea), M0-2 |
| §4 sources and registry | M6-1..M6-3, ADR-014, rule 0.2.3 |
| §5–§10 Talkiatry | §6.T, M4, §9.8 T-rows |
| §11–§17 Mayo | §6.H, M3, §9.8 H-rows, D-1 |
| §18 source systems | §5.1.2, M5-1 |
| §19 state and event consistency | ADR-002/004/008, §9.3 |
| §20 defects | §5.6, ADR-012, M5 |
| §21 historical and incremental | ADR-001, ADR-004, M2-6, §11 |
| §22 time | ADR-005, §9.4 |
| §23 configuration and assumptions | ADR-011, ADR-014, M6-2 |
| §24 repository | §7 |
| §25 outputs and metadata | §5.1, §5.4, §5.5 |
| §26 validation | §9 |
| §27 documentation | §10, M7 |
| §28 phases | §8 milestones |
| §29 non-goals | §11.2 (documented, not built); routing candidates without scores (§6.T.2 rule 3) |
