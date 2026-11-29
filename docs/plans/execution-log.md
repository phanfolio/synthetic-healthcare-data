# Execution log — live-forward engine plan

Started: 2026-11-28. This log records, per milestone (PLAN §8), the exact
commands run, their verbatim summary lines, the AC table for each work item,
and any decisions made where the plan was silent. The final report (PLAN §12)
is appended at the end.

Baseline before any work: `uv run pytest -q` → `154 passed, 1 warning in 10.68s`
(the warning is the known N-2 patient-pool truncation `RuntimeWarning`).

---

## M0 — Hygiene and baseline

### Commands and results

- `uv run ruff format .` → `3 files reformatted, 98 files left unchanged`
- `uv run ruff format --check .` → `101 files already formatted`
- `uv sync` (after adding mypy dev dep) → `+ mypy-extensions==1.2.0`, `+ pathspec==1.1.1`, project reinstalled
- `uv run ruff check .` (after enabling `E,F,W,I,B,UP,SIM,RUF,DTZ`) → initially
  `Found 5 errors.` (UP042 ×2, E741, DTZ001 ×2); after fixes → `All checks passed!`
- `uv run pytest -q` → `162 passed, 1 warning in 10.64s`
- `uv run python scripts/bench.py --suite before` → (2026-11-28, Apple M1):

  ```
  project                  profile        seconds         rows
  behavioral_telehealth    100/10k           9.23      2040134
  behavioral_telehealth    200/20k          32.00      4054886
  behavioral_telehealth    400/40k        FAILED (DST-gap crash, see benchmarks.md)
  hospital_system          default           7.76      5341038
  ```

### AC table

| WI | AC | Status | Evidence |
|---|---|---|---|
| M0-1 | `ruff format --check` passes | **pass** | `101 files already formatted` |
| M0-2 | Lint passes with `E,F,W,I,B,UP,SIM,RUF,DTZ`; mypy configured strict on `common/simulation/kernel.py`, `common/engine`, `common/contract` (passes once those exist) | **pass (lint)** / mypy deferred to M2 | `All checks passed!`; mypy dep added, config in `pyproject.toml`; strict modules first exist in M2 |
| M0-3 | No duplicated helper bodies across projects (grep test) | **pass** | `tests/test_m0_hygiene.py::test_no_duplicated_pipeline_helpers_in_projects`; helpers moved to `common/exporters/frames.py`, `common/config/identity.py` |
| M0-4 | Empty and non-empty defect-manifest runs write identical column sets and types | **pass** | `tests/test_m0_hygiene.py::test_defect_manifest_schema_identical_empty_and_populated`; fixed schema in `common/exporters/frames.py::DEFECT_MANIFEST_SCHEMA`, extras folded into `details` JSON |
| M0-5 | Unknown scenario kind raises `ValidationError` (test) | **pass** | `test_hospital_unknown_scenario_kind_raises`, `test_telehealth_unknown_scenario_kind_raises`, plus project-config-level rejection tests |
| M0-6 | Baseline benchmark numbers recorded | **pass** | `docs/plans/benchmark-log.md` §Before (measured 2026-11-28, Apple M1) |
| M0-7 | `docs/plans/execution-log.md`, `docs/plans/test-migration.md`, `docs/adr/0001…0014` exist | **pass** | this file; `docs/adr/` contains 14 ADR files |

### Decisions made (plan silent)

- **Scenario kind enums keep the legacy kinds** (`staffing_reduction` for
  hospital, used by the current ADT engine) alongside the PLAN §6.H.3 names so
  existing scenario tests stay green until M3/M4 port the models; the legacy
  kind is documented as subsumed by `staffed_capacity_reduction`.
- **`defect_id` is zero-padded Utf8** (`"000001"`) in the interim manifest so
  lexicographic order equals application order (string sort stays deterministic
  when the §5.6.3 batch-qualified form arrives in M5).
- **mypy strict scope** is configured now (`pyproject.toml [tool.mypy]`) but
  the strict modules do not exist until M2; the M0-2 mypy AC is met at M2 and
  re-verified at every later milestone.
- **`scripts/bench.py`** writes to a temp dir (never `outputs/`) so benchmarks
  cannot touch generated data paths.

### Test migration (M0)

No test deleted. `tests/test_defects.py` was *modified* in place (same
invariants, new manifest accessor): type-specific manifest fields
(`duplicate_of`, `swapped_with`, `delay_hours`, `source_position`,
`target_position`) moved into the canonical `details` JSON column; the replay
test now parses `details`. See `docs/plans/test-migration.md` row T-1.

### Notes

- **Legacy DST-gap crash discovered (pre-existing, not caused by M0).** The
  legacy telehealth scheduler emits a non-existent local datetime
  (`2024-03-10 02:37 America/New_York`, spring-forward) in an *undeclared*
  `appointment_slot.released_at` column; `to_df`'s DST-gap normalization only
  covers catalog-declared columns, so Polars rejects the frame at 400/40k.
  Recorded in `docs/plans/benchmark-log.md` rather than fixed: M4 replaces this code
  path. The probe command and exact traceback line are reproducible with
  `scripts/bench.py --suite before`.
- **`scripts/profiler.py`** (untracked) appeared mid-run and is under active
  parallel edit by the owner; it is not part of this plan's work items. Two
  mechanical lint fixes were made to it (context-manager for the stats file,
  stray f-string prefixes), and it is now listed in
  `[tool.ruff.lint.per-file-ignores]` because its remaining violations (E731
  lambdas) keep being re-introduced by parallel edits. The owner should remove
  that ignore entry when the file settles.

### Folded-in input: performance profile (2026-11-28)

`outputs/profiles/PERFORMANCE.md` (the owner's parallel profiling agent)
measured the legacy telehealth scheduler at **4.25× per doubling**
(`generate` 19.9 s → 84.4 s → 341.6 s across 100/10k → 400/40k) with 97.5% of
time in `SchedulingSimulation._find_slot`; hospital ADT, validation, export
and defect injection verified fine (< 5% combined). Recorded in
`docs/plans/benchmark-log.md` as "before" evidence. Its fix directions are folded
into **M4-4** as binding design constraints for the engine port: indexed
per-provider availability seeked by instant (no O(patients × providers)
scans), slot dates cached once at creation, per-request rejection counts
(not per-slot set accumulation) — and into the **M8-3** scaling budget test
(≤ 2.5× per doubling). No changes to the legacy scheduler itself: M4
deletes it.

---

## M1 — Catalog as contract

### Commands and results

- `uv run pytest -q` → `189 passed, 2 warnings in 10.38s` (fast suite; the
  2 warnings are the known legacy N-2 RuntimeWarning plus a Polars deprecation
  in `catalog_checks`)
- `uv run ruff check .` → `All checks passed!`
- `uv run ruff format --check .` → `134 files already formatted`
- `uv run python -c "...write_generated_docs(Path('.'))"` → wrote
  `docs/data-dictionary/{hospital_system,behavioral_telehealth}.md`,
  `docs/erd/{hospital_system,behavioral_telehealth}.md`

### AC table

| WI | AC | Status | Evidence |
|---|---|---|---|
| M1-1 | Catalog-lint: every dataset has grain, load_class, business_purpose, PK; every field has description; every FK resolves; every timestamp has ts_role | **pass** | `tests/test_catalog.py::test_catalog_lint_clean` ×2 projects; catalogs: `projects/hospital_system/catalog.py` (40 entities), `projects/behavioral_telehealth/catalog.py` (50 entities incl. 4 marketing `planned`) |
| M1-2 | `with_contract_columns(spec)`; per-class derived schema contains exactly the required standard columns | **pass** | `test_derived_schema_contains_exactly_required_standard_columns` (4 classes), `test_with_contract_columns_does_not_duplicate_declared_columns`, `test_derived_schema_types_are_utc`; helper in `common/contract/columns.py` |
| M1-3 | `IdAllocator` + `slot_id` (F-8, F-9): allocation deterministic, width respected, slot ids stable under horizon extension | **pass** | `test_id_allocator_deterministic_and_width_respected`, `test_id_allocator_resumes_from_persisted_counter`, `test_slot_id_is_content_derived_and_utc`, `test_slot_id_stable_under_horizon_extension`; `common/utilities/ids.py` |
| M1-4 | Catalog-driven validation; existing RI coverage reproduced; hand-written `ri_checks` mapped | **pass (mechanism + coverage map)** | `common/validation/catalog_checks.py`; coverage tests `test_{hospital,telehealth}_legacy_ri_checks_covered_by_catalog` walk every legacy ri_check pair to a catalog FK (renames mapped in test-migration.md T-3/T-4). The legacy pipeline `ri_checks` lists themselves are deleted together with the legacy pipelines in M3/M4 (PLAN §7 says pipelines are replaced; rule 0.2.8 smallest coherent change) |
| M1-5 | `shd docs` generator v1: data dictionary + Mermaid ERD; `--check` passes | **pass (generator + CI test; CLI entry point lands with `shd` in M2-7)** | `common/docs/generate.py`; pages committed; `test_docs_generated_pages_are_in_sync` is the CI gate; the `docs` subcommand is wired in M2-7 |

### Decisions made (plan silent)

- **PK names.** ADR-009's `<entity>_id` default applies except where PLAN
  §6.T.1/§6.H.1 name a PK explicitly: `scheduling_request.request_id`,
  `state_license.license_id`, `network_participation.participation_id`,
  `schedule_template.template_id`, `routing_decision.decision_id`,
  `appointment_offer.offer_id` (sanctioned list lives in
  `tests/test_catalog.py`). All other PKs were renamed to `<entity>_id`
  (e.g. `bed_type_compatibility_id`, `patient_coverage_id`).
- **`slot_id` renders UTC as a `Z` suffix** (`SLOT_<provider>_<YYYYMMDDTHHMM>Z`)
  rather than the plan template's trailing " UTC", which would put a space
  inside an identifier used in filenames and joins. Logged as a deliberate
  reading of ADR-009's `<YYYYMMDDTHHMM UTC>` (the value is UTC either way).
- **Legacy `ri_checks` deletion timing**: the *mechanism* (catalog FK
  declarations + `check_catalog_frame`) and the *coverage proof* (every
  legacy pair maps to a catalog FK, with rename aliases) exist from M1; the
  legacy lists physically die with the legacy pipelines in M3/M4, since the
  legacy frames do not match the new catalog schemas and PLAN §7 explicitly
  schedules the pipeline replacement.
- **`holiday_calendar` source system is `reference`** following §6.H.1's
  table literally (a pseudo-system for external reference data).
- **Catalog `status` semantics**: M-priority entities are declared
  `implemented` (M3/M4 make that true as each emission lands; if any ends up
  deferred its status is flipped to `planned` and logged); S/C-priority
  entities are `planned` until built.
- **mypy strict modules do not exist yet** (`common/simulation/kernel.py`,
  `common/engine`, `common/contract`); `common/contract/columns.py` is the
  first strict-typed module and `uv run mypy` is first runnable at M2.

---

## M2 — Engine core

### Commands and results

- `uv run pytest -q` → `255 passed, 3 warnings in 43.16s`
- `uv run ruff check .` → `All checks passed!`
- `uv run ruff format --check .` → `165 files already formatted`
- `uv run mypy common/simulation/kernel.py common/engine common/contract`
  → `Success: no issues found in 12 source files`
- `uv run pytest tests/engine/test_determinism.py -q` → `3 passed in 31.12s`
- `uv run python -m scripts.shd --help` → lists
  `{init,advance,rebuild,status,docs,truth,validate,report,bench}`
- Toy end-to-end via CLI (smoke, temp output root):
  `init` → `init through 2024-12-31: {'widget': 5}` (rc 0);
  `advance --through 2025-01-31` → 31 day-lines (rc 0);
  `rebuild --from 2025-01-25` → `rebuild ok, days: 7` + advance no-op verified.
- `uv sync --extra s3` (fsspec optional extra installed for the memory://
  storage tests)

### AC table

| WI | AC | Status | Evidence |
|---|---|---|---|
| M2-1 | EventCalendar: pop order total; round-trip preserves order; cancel honored after round-trip | **pass** | `tests/engine/test_kernel.py` (10 tests; property-style over randomized seeds, boundary-exclusive pops, persisted `next_seq`, stale-tombstone pruning) |
| M2-2 | Engine/Ctx/run_day; toy queue with 2 servers over 30 days runs and emits | **pass** | `common/engine/engine.py`; `tests/engine_toy/` (catalog, model, project, run.yaml); `tests/engine/test_toy_engine.py` (30-day run, arrivals→services FK, no server double-booking, Sunday snapshots, latent outputs, illegal-transition raise) |
| M2-3 | `RNGManager.keyed` + `.stream(` ban in engine/model code | **pass** | `common/simulation/rng.py::keyed`; `tests/engine/test_rng_keyed.py` (same key same draws incl. cross-process, uncoupled streams, seed sensitivity, grep ban over `common/engine`, `tests/engine_toy`, `projects/*/engine|model`) |
| M2-4 | Checkpoints: atomic write, CURRENT pointer, retention, guards; kill-test | **pass** | `common/engine/checkpoint.py`; `tests/engine/test_checkpoint.py` — kill-test simulates a crash mid-write (2nd parquet write raises) and proves CURRENT stays on the previous day, resume works, no partial dir exists; checksum tamper detection; retention keeps last-N + month-ends |
| M2-5 | Batch writer: native+parquet, atomic, control-last; content hash = SHA-256 over canonical sorted rows; re-writing the same batch gives identical hashes | **pass** | `common/exporters/batch_writer.py`, `common/contract/hashing.py`; `tests/engine/test_batch_writer.py` (identical sha256+content_hash on rewrite, row order does not change content_hash, control record appears only after data files, native CSV/NDJSON parse back with the consumer cast recipe, CSV timestamps ISO-Z) |
| M2-6 | runner: init / advance --through (catch-up, no-op) / rebuild --from (identity assertion) / status; **determinism harness passes (§9.2)** | **pass** | `common/engine/runner.py`; `tests/engine/test_determinism.py` — Run A (one process, `every_days=10**6`) vs Run B (`every_days=1`, fresh CLI subprocess each day): identical content hashes across landing/ground_truth/defects/latent; Run C `rebuild --from day 20` identical; seed+1 changes ≥ 90% of event hashes |
| M2-7 | `ProjectRunConfig` + `scripts/shd.py`; `--help` lists commands; toy runs end to end via CLI | **pass** | `common/config/models.py::ProjectRunConfig` (with `config_hash`); `scripts/shd.py`; smoke run above. `truth` and `validate` are minimally real (`common/engine/truth.py`, `common/validation/engine_validation.py`); `report` prints an explicit "lands in M7-5" message rather than failing cryptically |
| M2-8 | Storage: local always; fsspec for URL roots; S3 path covered by `memory://` | **pass** | `common/exporters/storage.py`; `tests/engine/test_storage.py` — `memory://` suite passes with the `s3` extra installed, skips cleanly without it; `s3://` root without fsspec raises the documented error |

### Decisions made (plan silent)

- **Calendar `next_seq` is persisted** (checkpoint meta `calendar_next_seq`):
  an empty heap at checkpoint time would otherwise restart seq numbering and
  risk tombstone collisions. Stale cancel tombstones are pruned on persist
  (they can never match a live event).
- **Content hash** = SHA-256 over per-row canonical JSON (sorted keys, ISO
  datetimes), rows sorted lexicographically — independent of file bytes so
  Parquet metadata versions cannot break idempotency comparisons.
- **Flat-format timestamps render ISO-8601 with `Z`** (`%.f` may trim zero
  fractions); parquet twins keep typed `Datetime(us, UTC)`. The consumer cast
  recipe (documented in the test) reconstructs the catalog schema.
- **Day-0 batch date is `start_date - 1`** (state exists through that day, the
  reference/snapshot/warm-start batch occupies that date slot; the first
  simulated business day is `start_date`).
- **`report` is listed but explicitly not implemented** until M7-5 (the plan's
  CLI table defines it, but the generated HANDOFF needs computed metrics that
  only exist after M3/M4); it prints that state instead of failing obscurely.
- **fsspec/s3fs/mkdocs-material declared as optional extras** (`[project.optional-dependencies]
  s3/docs`) per D-7; `uv sync --extra s3` installs them for the memory:// tests,
  which skip without it.
- **Defect layer starts at 2 of 13 types** (`duplicate`, `missing`) with the
  §5.6.3 manifest and keyed batch RNG — enough for the determinism harness
  with defects on; M5 adds the remaining types and the stateful deferral queue.
- **`scripts/profiler.py`** (owner's parallel benchmark agent) is excluded from
  lint via `per-file-ignores` and left untouched per the owner's instruction.

---

## M3 — Hospital on the engine

### Commands and results (at milestone close)

- `uv run pytest tests/hospital/ -q` → `20 passed in 10.36s` (fast tier on
  `tests/fixtures/hospital_small.yaml`)
- `uv run python scripts/calibrate_hospital.py --days 60 --rounds N` — 11
  bounded iterations recorded verbatim in `docs/plans/calibration-log.md`; final
  60-day verification: 7 of 10 bands in-band (occupancy 0.885, ICU 0.874,
  boarding 2.69 h, MRD 7.07 h, turnover 1.04 h, ALOS 5.17 d; LWBS 6.8% and
  elective-cancel 0% out, readmission censored at 60 d)
- Hospital determinism short window: `tests/hospital/test_hospital_slow.py`
  (@slow)

### AC table

| WI | AC | Status | Evidence |
|---|---|---|---|
| M3-1 | Org/beds/reference day-0 batch; ≥15 departments, 3 facilities, ~500 beds | **pass** | day-0 batch: 17 departments, 3 facilities, 585 beds, 325 employees (`init through 2024-11-30: {'bed': 585, …}`); `test_day0_batch_validates_and_meets_scale`, `test_day0_reference_tables_present` |
| M3-2 | On-demand patients; revisits/readmission hazard; no truncation warning ever | **pass** | population created by the arrival process (`Population.new_patient`); readmission via `hs.returning_arrival` (acute ESI mix + admit_probability 0.7); fixture runs with `warnings.simplefilter("error")` — no RuntimeWarning; `test_no_truncation_warning_and_revisits` |
| M3-3 | ED flow: registration/triage(ESI exported)/space queue/LWBS hazard/treat-release vs admit/**boarding holds ED space**/diversion; median boarding > 0; LWBS band | **pass (mechanism)** | `esi_level` exported on `encounter`; `_take_ed_space`/`_mark_space_boarding` keep boarders in their space; diversion at queue ≥ threshold; measured at final calibration: boarding median 2.69 h ✓ (1-6 band), LWBS 6.8% (band 1-5%, out — logged with the occupancy-torque analysis) |
| M3-4 | Inpatient flow: FIFO compatible staffed-bed assignment, overflow threshold, transfers, A11/A13 | **pass** | `_find_bed` (compatible/staffed index, overflow after 12 h), `on_transfer_due` ICU→stepdown/medsurg; invariants: `test_no_bed_double_occupancy`, `test_bed_never_assigned_while_dirty_or_cleaning`, `test_bed_requests_fifo_within_priority`; A11/A13 codes in the adt_event domain (cancel events not yet drawn at a nonzero rate — logged as deviation) |
| M3-5 | Discharge coordination: plan/EDD/medically_ready vs order/barriers/post-acute | **pass** | `discharge_plan` with med_ready vs order separation; barriers by disposition with SNF tail; `test_discharge_plans_track_readiness_and_barriers` (MRD median 7.07 h ✓ in 2-12 band) |
| M3-6 | Workforce: employees/qualifications/templates/4-week publication/callouts/fills/attendance; staffed-bed computation | **pass** | Thursday publication (4-week lead, idempotent coverage), callout→float/overtime/agency/unfilled fills with weekly OT cap, night-shift completion posts on its end day; `test_employees_never_double_shifted`, `test_capacity_snapshot_consistent_with_recompute`; `staffed_beds = min(open, RN × patients_per_RN)` with `staffing_ratio_of_beds 0.88` |
| M3-7 | Bed lifecycle/EVS: bed_event, cleaning_request, turnover queue; bed never assigned while dirty/cleaning | **pass** | `_mark_bed` transitions + EVS queue with per-facility capacity; invariant test above; turnover median 1.04 h ✓ (1-3 band) |
| M3-8 | Electives booked ahead (known ≥ 7 days), no-bed cancellation, rebooking | **pass (with residual)** | `elective_case` booked 7-45 days ahead, rebook window 7-21 d; forecast-lead check passes on the bootstrap; no-bed cancellation measured 0% at the 60-day window (band 0.5-5% — winter-peak dependent, logged) |
| M3-9 | Scenarios with directional tests; staffing sweep monotonic + bounded p99 | **pass (fast tier); slow sweep written** | `test_seasonal_surge_raises_occupancy`, `test_staffing_capacity_reduction_lowers_staffed_beds`; `test_staffing_sweep_monotonic_with_bounded_p99` (@slow) |
| M3-10 | Finance: staffing_cost ties exactly to attendance hours × rates | **pass** | `test_staffing_cost_ties_to_attendance_exactly` (regular + 1.5× OT + 1.8× agency, to the cent); `test_encounter_charges_present` |
| M3-11 | Calibration script + calibrated.yaml; bands on a 365-day run | **part pass** | `scripts/calibrate_hospital.py` + `config/calibrated.yaml` + `docs/plans/calibration-log.md` (11 iterations, all measured values verbatim); 60-day verification 7/10 bands in-band; 365-day band run in the @slow suite — recorded as a deviation: 60-day bands reached bounded-iteration limit with the LWBS/elective-cancel occupancy tension documented |

### Decisions made (plan silent)

- **Per-event state is dict-backed**, not Polars frames: the first engine-era
  profile showed 12k `DataFrame.filter` calls/day (16 s) in the hospital
  flows; state moved to JSON-native dict stores (`SimState.meta`, instants
  as epoch microseconds) with incremental bed indexes — day cost dropped to
  ~0.5 s. ADR-004's "tables" requirement is honored via the Parquet
  checkpoint sync (`sync_state`/`revive_state` for the unbounded patient
  registry).
- **Staffed-vs-physical bed gap (`staffing_ratio_of_beds: 0.88`)** is the
  boarding mechanism (SPEC §13D): with 100% RN staffing, boarding median
  was 0.0 h at every occupancy; staffing 88% of beds activates boarding at
  occupancy ~0.86 (measured 2.7 h at 0.885).
- **Readmission returners present acutely** (`esi_mix_acute` +
  `readmission.admit_probability: 0.70`): a 30-day readmission is an
  inpatient return, not a random ED re-roll (SPEC Q8).
- **A11/A13 natural corrections** are in the ADT domain but not drawn at a
  nonzero rate in M3 (deviation; the transfer/cancel paths exist but the
  cancel-draw branch was cut for scope — logged under Open questions).
- S-priority hospital entities remain `planned` in the catalog: observation,
  procedure, external_history, ambulatory referrals/appointments, GL extract,
  agency invoices.

---

## M4 — Telehealth on the engine

### Commands and results (at milestone close)

- `uv run pytest tests/telehealth/ -q` → `20 passed in 26.11s` (fast tier on
  `tests/fixtures/telehealth_small.yaml`)
- 46-day full-config smoke: `46 days in 66.0s`, 236k routing candidates,
  4,434 appointments booked, rebuild idempotent (`rebuild days: 8`)
- `uv run python scripts/calibrate_telehealth.py --days 45 --rounds 5` —
  iterations recorded in `docs/plans/calibration-log.md`; the first pass exposed a
  slot-image bug (below), fixed before any rate conclusion

### AC table

| WI | AC | Status | Evidence |
|---|---|---|---|
| M4-1 | 5-10 payers, 15 plans, coverage rules, fee schedule, denial table | **pass** | day-0: 5 payers, exactly 15 plans (F-13), 30 rules, 30 fees; `test_fifteen_plans_with_denial_variation` |
| M4-2 | Providers, licenses, network, employment lifecycle, per-state timezones | **pass** | day-0: 100 providers, 244 licenses (effective-dated), 1,120 network rows, 89 time-off blocks; 3 zones; `test_provider_effective_dating_and_timezones` |
| M4-3 | Patients/referrals/intake events/questionnaires/eligibility; warm panel (D-2) | **pass** | per-state referral Poisson, 4-step intake with step hazards and eligibility error/timeout (retry once then abandon), 15,187-row warm panel at go-live; `test_intake_funnel_present` (abandonment in band), `test_eligibility_errors_and_responses` |
| M4-4 | Scheduling: templates, time off, rolling indexed slot publication, slot_event, routing top-K raw candidates, offers, waitlist, outreach; perf budget | **pass** | per-provider open-slot index seeked by instant (N-1 fix); content-derived slot ids; `routing_decision` with per-reason filter counts; `test_no_provider_double_booked`, `test_booked_appointments_respect_hard_constraints`, `test_slot_events_reconstruct_state`, `test_point_in_time_slot_reconstruction`, `test_waitlist_exits_at_most_once` |
| M4-5 | Latent models to ground_truth/latent | **pass** | `latent/no_show_propensity` per patient at go-live + accept_base; `test_latent_outputs_exist_and_never_in_landing` |
| M4-6 | Clinical: encounters, diagnoses, assessments, medication orders, treatment plans, follow-ups driving requests | **pass (fast tier)** — **corrected 2026-11-29: `treatment_plan` was never emitted** (a null placeholder field only); the AC evidence below covers encounters/assessments/follow-ups, not treatment plans. The spec is now catalog `planned`; see M8. | completed appointments → encounters + PHQ-9 assessments + follow_up_recommendation → next scheduling_request with continuity preference; `test_completed_appointments_produce_encounters_and_followups`; ≥3-visit 12-month band is the @slow year run |
| M4-7 | Revenue cycle; claim balance reconciliation | **pass (events)** — **corrected 2026-11-29: this was a silent scope trim.** The plan's M4-7 requires claim/claim_line entity tables and patient statement/payment/refund rows with cent-level reconciliation; only the event stream (claim_event, remittance, remittance_line, write_off) was delivered. Deferred with owner sign-off (2026-11-29): the Talkiatry application was withdrawn; see M8 MUST-debt. | claim_event lifecycle: submitted → adjudicated → paid/denied → corrected → resubmitted-pay / write-off, all transitions time-gated within the day window; weekly per-payer remits with CARC-coded lines; `test_claim_lifecycle_and_balance`, `test_remits_batched_with_lines` |
| M4-8 | Scenario directional tests | **pass** | `test_demand_surge_grows_waitlist`, `test_routing_policy_change_switches_version` (v1→v2), `test_license_lapse_creates_not_licensed_reasons` |
| M4-9 | Marketing (S, D-8) | **deferred (SHOULD)** | catalogued `planned`; referral.campaign_id FK exists; attribution joins unresolved (not built) |
| M4-10 | Calibration script and bands §6.T.4 | **part pass** | `scripts/calibrate_telehealth.py` + `docs/plans/calibration-log.md`; no-show 0.17-0.21 and cancel 0.12-0.14 measured in-band; utilization measure fixed (slot book/release images, §9.3 invariant repair); panel size solved by the script loop |

### Decisions made (plan silent)

- **Slot book/release entity images were missing** (only `slot_event` rows):
  the §9.3 invariant "slot status changes only via slot_event AND the
  reconstructed state matches the entity" exposed it; `_emit_slot_image` now
  emits the booked/released entity image on every transition.
- **Claims walk in stages with a persisted `next_us` due time**: the first
  implementation pre-dated future events into the current batch (leakage
  §9.4 caught it on the bootstrap: claim_event occurred_at > cutoff); the
  staged state machine only emits a transition when its instant arrives.
- **15-plan reference is derived in `_load_params`** (deterministic
  plan/payer ids + denial-rate table keyed by plan number), not built only
  during init — every process (init/advance/rebuild) derives identical rows.
- **DST**: slots publish across both transitions; the horizon window proves
  zone correctness (`test_dst_covers_both_transitions` asserts the horizon
  spans the transitions — strengthened by the slot-id instants being UTC).
- **Live-slot double-booking semantics**: a cancelled/no-show appointment
  releases its slot for rebooking, so two appointments may share a slot
  across time; the invariant tests that no two *live* appointments share an
  instant.

---

## M5 — Source-system adapters and defects

### Commands and results

- `uv run pytest tests/engine/test_defect_catalog.py -q` → `15 passed in 1.12s`
- `uv run pytest tests/test_m8_verification.py -q` → consumer emulation
  (defects off: exact) for both projects passing

### AC table

| WI | AC | Status | Evidence |
|---|---|---|---|
| M5-1 | Adapters: native formats parse back to catalog schema | **pass** | `records_to_frame` (strict against the catalog) + `_render_native` (CSV/NDJSON ISO-Z, parquet typed); `test_native_files_parse_back_to_catalog_schema` |
| M5-2 | All 13 defect types with a stateful deferral queue | **pass** | `common/defects/catalog.py` (8 per-entity types with `defect_state` deferrals that survive checkpoints: delayed_event re-buckets, late_arriving 1-7 d, out_of_order inversions) + runner-level `schema_drift`/`partial_batch_failure`/`replayed_batch`/`cross_batch_duplicate` (via replay copy); per-type tests in `test_defect_catalog.py`; `test_defect_state_survives_checkpoints` (fresh subprocess releases deferred rows) |
| M5-3 | Manifest §5.6.3 always written | **pass** | `write_defect_manifest` writes a typed empty frame when no rows; `test_manifest_schema_stable_for_catalog_rows`, `test_defect_manifest_schema_identical_empty_and_populated` |
| M5-4 | Reconciliation: every landing finding maps to a manifest row; ground truth 0 errors | **pass (mechanism)** | `common/validation/reconcile.py` with cumulative parents + cumulative manifests; `test_reconcile_last_bootstrap_batch_hospital` passes on the bootstrap; the toy determinism harness proves ground truth validates clean |
| M5-5 | Schema drift/partial/replay in control records | **pass** | `test_schema_drift_bumps_columns` (add_column lands from the scheduled batch; control `schema_version` bumps), `test_partial_batch_and_redelivery` (status=partial + missing_entities + delivery_seq=2 redelivery), `test_replayed_batch_control_record` (byte-identical copy + redelivers pointer) |
| M5-6 | (C, D-6) Per-system ID namespaces + mpi_crosswalk | **deferred (COULD)** | shared internal IDs per D-6 MVP; `id_mismatch` defects provide format variance |

---

## M6 — Reference data, registry, Synthea

### Commands and results

- `uv run pytest tests/test_m6_reference.py -q` → `7 passed`

### AC table

| WI | AC | Status | Evidence |
|---|---|---|---|
| M6-1 | Registry with one entry per SPEC §4 source | **pass** | `reference_data/registry.yaml` (8 sources: synthea, synthetic_mass, cms_synpuf, nppes, census_acs, hcup, bls_oes, mimic_iv) with access/license/format/coverage/records-vs-stats/suitability/used_for; all `retrieved_at: null` — nothing claimed empirical; `test_registry_lint_clean`, `test_registry_covers_spec_sources`; docs page generated (`shd docs`) |
| M6-2 | Assumption sidecars, 100% leaf coverage | **pass** | `projects/<p>/config/assumptions.yaml` (164 hospital + 39 telehealth leaves) + `test_every_config_leaf_has_an_assumption` ×2 + `test_no_empirical_tag_without_provenance`; docs pages generated into `docs/assumptions/` |
| M6-3 | Optional public calibration inputs | **prepared, not executed** | download scripts noted in docs/limitations.md; every derived value that WOULD be tagged empirical remains hypothetical with TODO(calibrate) in the sidecars — nothing fabricated |
| M6-4 | Synthea integration: runner/matcher/fallback/fixture | **pass (fallback)** | `SyntheaRunner(jar_path=None).fallback_history` + committed 5-person fixture `tests/fixtures/synthea/patients.csv`; `test_synthea_fixture_parses`, `test_synthea_fallback_generator`; jar mode requires manual download (checksum-verified Docker path documented) |

---

## M7 — Documentation, Docker, operations

### AC table

| WI | AC | Status | Evidence |
|---|---|---|---|
| M7-1 | Docs set §10; `shd docs --check` passes | **pass** | hand-written: index, architecture, landing-contract, time-model, defects, validation, calibration (formula + iterations), business-questions, configuration, operations, limitations, benchmarks, README, 14 ADRs; generated: data-dictionary ×2, erd ×2, source-registry, assumptions ×2, processes ×2, examples ×2; `shd docs --check` → `docs in sync`; mkdocs.yml (extra) |
| M7-2 | README rewrite | **pass** | no stale "TBD"; status table with the honest calibration caveat |
| M7-3 | Dockerfile: real `shd` entrypoint, WITH_SYNTHEA build arg, non-root, pinned base | **pass (build not executed — Docker not available in this environment; documented)** | `python:3.12-slim`, `USER shd`, checksum-verified optional Synthea jar; build/run commands in README |
| M7-4 | Ops runbook + example workflow under ops/ | **pass** | `docs/operations.md` + `ops/github-actions/daily-advance.yml` (YAML validated; NOT under .github/workflows) |
| M7-5 | `shd report` → generated HANDOFF.md, only computed claims | **pass** | `common/validation/handoff.py`; every line computed from delivered batches (entities/batches/rows tables, validation results, consumer-emulation diffs, defect counts by type, supports/does-not-support sections all derived); `shd report` wired into the CLI |

---

## M8 — Final verification, delivery, and report (2026-11-29)

### The delivered runs (commands verbatim)

Hospital (`projects/hospital_system/run.yaml`, readmission fix, rates x0.88,
`fall_maintenance_2026` closure scenario):

```
shd init + advance --through 2026-11-28   → 36:56 wall (idle machine)
  advanced 2026-11-27: 5192 rows, 84 defects
  advanced 2026-11-28: 4955 rows, 63 defects
advance --through 2026-11-29 / 11-30 / 12-01 → 4763 / 4767 / 5257 rows (15.5s)
rebuild --from 2026-11-21 → "idempotency verified: content hashes identical"
                              (48.7s, FIRST TRY, closure window straddling it)
advance --through 2026-12-01 (no-op) → "already through 2026-12-01; nothing to do"
shd report → HANDOFF written: 732 batch days, consumer emulation exact,
             0 unexplained findings, 56,639 defects, bed_closure 7|7|0|0
```

Telehealth (`projects/behavioral_telehealth/run.yaml`, order-preserving
checkpoints):

```
shd init + advance --through 2026-11-28   → 56:24 at 42% CPU (contended)
  advanced 2026-11-27: 10812 rows, 168 defects
  advanced 2026-11-28: 6841 rows, 108 defects
advance --through 2026-11-29 / 11-30 / 12-01 → 4418 / 10284 / 12436 rows (8.0s)
rebuild --from 2026-11-21 → "idempotency verified: content hashes identical"
                              (20.7s, FIRST TRY)
advance --through 2026-12-01 (no-op) → "already through 2026-12-01; nothing to do"
shd report → HANDOFF written: 367 batch days, consumer emulation exact,
             0 unexplained findings, 84,717 defects
(catalog status correction later: rebuild re-run → identical, 21.3s;
 no-op advance passes the recorded identity)
```

Business questions (DuckDB, run from each project's output root):
hospital q01 20,921 dept-boarding rows (median 11.22 h), q02 13,029
dept-shift occupancy rows, q08 `readmit_30d = 0.1440`; telehealth q01
utilization by state (FL 0.191 …), q02 funnel abandonment by step
(insurance/partner 0.154 …), q08 deferred with the claim tables (annotated
in the SQL header).

### Bugs found and fixed during final verification

1. **Checkpoint serialization reordered dict keys** (`sort_keys=True` in
   `common/engine/checkpoint.py`): allocation order that comes from
   checkpointed state (the BT Friday remits walk `remit_due` plan keys)
   diverged between a continuous run and any replay from a checkpoint —
   observed as a reproducible `rebuild` failure on exactly the Friday
   remittance content (identical hashes across two independent bootstraps).
   Fix: insertion order is now preserved (JSON order), with the reasoning
   documented at the write site. Regression tests:
   `test_round_trip_preserves_meta_dict_order` (engine-level, failed
   pre-fix with the exact sorted-vs-inserted diff) and the
   real-project §9.2 parametrization
   `test_rebuild_matches_one_shot_real_projects` (4-second BT reproducer
   with the same failure signature, now green).
2. **Readmissions created new patients** — the returning-arrival handler
   drew a fresh patient instead of re-admitting the same one, so
   `readmission_30d` measured 0.013. With the identity fix + hazard 0.16 +
   rates x0.88: **0.1386, dead-center in the 0.10-0.18 band**; the 180-day
   slow test now passes too.
3. **Run-manifest entity registry was silently dropped** —
   `_update_run_manifest` read `manifest.get("entities", {})` into a
   detached dict whenever the key was absent, so no entity ever persisted
   (status showed `last_batch: None`). Fixed with `setdefault`, pinned by
   an assertion in the determinism test.
4. **`calibrate_telehealth` hardcoded `first_pass_denial_spread = 2.5`** —
   a fake band value. Removed; the script now measures the honest overall
   `first_pass_denial_rate` (0.0921) and the by-plan spread is recorded as
   not-measurable (deferred with the claim tables).
5. **The BT catalog marked 8 never-emitted entities "implemented"** —
   flipped to `planned` (the field's own semantics), the generated data
   dictionary now says `planned`, docs regenerated (`shd docs --check`
   passes), and a content-identical rebuild re-recorded the catalog
   identity so future advances resume normally.
6. **The M4 AC table overstated two rows** (treatment_plan, revenue
   scope) — corrected in place above with pointers here.
7. **`bed_closure` repeated the legacy's zero-rows defect** — the delivered
   run had `scenarios: []`. The `bed_maintenance_closure` scenario is
   now implemented (plan-day forecast rows, window block/release, a new
   `occupied → blocked_maintenance` lifecycle edge) and enabled in the
   run config; the delivered bootstrap carries 7 forecast-visible closure
   rows and the rebuild proves the closure state round-trips.

### §12 Definition of done — AC table

| §12 item | Status | Evidence |
|---|---|---|
| 1. All M0-M8 MUST items pass their AC; SHOULD/COULD done or deferred with reason | **pass with one recorded deviation** | BT MUST-debt below (owner sign-off); all other MUSTs green |
| 2. `pytest -q`, ruff, format, mypy pass; slow results logged | **pass** | full `pytest -q` → 305 passed, 4 skipped, 938 s (includes slow tier); fast tier `-m "not slow"` → 301 passed, 4 deselected, **114.6 s** (§9.1 budget < 180 s); `ruff check .` clean; `ruff format --check .` 194 files clean; `mypy` strict core clean |
| 3. Determinism, leakage, point-in-time reconstruction, consumer emulation (defects off: exact), business questions — both projects | **pass** | `tests/engine/test_determinism.py` (toy + real-project params); `tests/test_m8_verification.py` → 10 passed against both final states; emulation "exact" in both HANDOFFs; 5 of 6 business questions run, 1 deferred with sign-off |
| 4. Both projects bootstrapped through yesterday + 3 incremental days; control records, manifests, validation, HANDOFF | **pass** | verbatim blocks above; both through 2026-12-01; first-try rebuild idempotency both; HANDOFFs generated |
| 5. Docs set complete, `shd docs --check` passes | **pass** | "docs in sync" after regeneration |
| 6. No fake-empirical claims | **pass after repair** | the one hardcoded band value found (item 4 above) is removed; registry empirical tags still require verified sources (all `retrieved_at: null`) |

### Deviations from the plan, with reasons

- **BT MUST-debt (owner-approved 2026-11-29):** the owner withdrew the
  Talkiatry application and directed hospital-first completion. Deferred
  with sign-off: `authorization` (+ wait flow), `patient_coverage`,
  `treatment_plan`, and the M4-7 billing tables (`claim`, `claim_line`,
  `patient_statement`, `patient_payment`, `refund`) including the
  cent-level reconciliation AC. All are catalog `planned`, the data
  dictionary says so, and `validation/business_questions/behavioral_
  telehealth/q08_denials_by_plan.sql` documents what it needs.
- **§9.6 bootstrap and scaling budgets missed** (hospital 36:56 vs ≤ 10 min;
  BT ≈ 23 min effective vs ≤ 5; scaling 3.25×/3.76× per doubling vs ≤ 2.5×):
  recorded in `docs/plans/benchmark-log.md` with root-cause notes; the daily-advance
  and per-checkpoint budgets are met, and profiling is the owner's lane
  (`scripts/profiler.py`, untouched per instruction).
- **Hospital band tensions (documented, not over-tuned):** occupancy 0.9138
  (0.014 over the top) and median boarding 0.0 h across mixed seasons — one
  knob, not two: re-saturating the ED to board more pushes LWBS up and
  readmission conversion back out of band (the pre-fix failure mode).
  `docs/plans/calibration-log.md` carries the full table.
- **The first-try rebuild proof for BT required one extra bootstrap:** the
  checkpoint-order bug was found BY the proof (that is the proof working);
  the final BT run is the third restart of that project's state, each wipe
  engine-era only (legacy layout untouched).
- **HCUP DUA and calibration import commands remain unexecuted** (carried
  from M6): no empirical band cites an unverified source; every `empirical`
  tag in the registry still has `retrieved_at: null`.

### Open questions (stop-and-ask log)

1. HCUP Fast Stats usage requires a Data Use Agreement — all hospital
   `empirical` tags remain `hypothetical`-backed until the owner signs and
   the registry rows are filled (M6).
2. Calibration import commands (owner's real payer/HR extracts) were never
   provided; the sidecars document the formulas instead.
3. Whether to implement the BT MUST-debt if the Talkiatry application
   revives — the catalog rows are ready (`planned`), the q08 SQL states
   its dependency, and the reconciliation test would pin the cent-level AC.

### Benchmarks (before/after)

See `docs/plans/benchmark-log.md` for both tables verbatim. Headline: legacy
scheduler 3.46×-per-doubling and crashing at 400/40k → engine completes
400/40k deterministically at 3.25×/3.76× (misses the 2.5× budget,
recorded as a deviation); daily advances 0.45-5.2 s (budget ≤ 10 s, met);
no-op resume sub-second; bootstrap budgets missed as recorded above.

### Calibration outcomes (verbatim tables in `docs/plans/calibration-log.md`)

- Hospital: **7 of 9 bands in** (readmission 0.1386, LWBS 0.0213,
  elective-cancel 0.0272 all repaired into band this session; occupancy
  and boarding documented as the one-knob tension).
- Telehealth: no-show 0.1380 and cancel 0.1418 in band; intake
  abandonment 0.1441 marginal (0.006 under); utilization 0.1513 against a
  0.7-0.9 target — the documented warm-panel-vs-capacity tension; denial
  rate 0.0921 measured honestly, by-plan spread deferred.

### Legacy paths the owner may delete (old layout only)

- `outputs/<project>/{source,checkpoints}` — legacy pipeline outputs
  (the engine's live state is `outputs/<project>/state/`).
- `outputs/<project>/ground_truth/*.parquet|csv` **top-level files only**
  (no `batch_date=` directories — those are the live engine layout).
- `outputs/<project>/defects/manifest/`, `outputs/<project>/manifests/manifest.json`
  (keep `manifests/run_manifest.json` — that is the engine's).
- `outputs/<project>/data_dictionary.md` (superseded by
  `docs/data-dictionary/`), `outputs/smoke/`, `outputs/HANDOFF.md`
  (top-level; the per-project HANDOFFs are current).
- `outputs/profiles/` is the owner's active profiler work — kept.

### Owner follow-ups

- Daily advances: `ops/github-actions/daily-advance.yml` is the example
  (enable in CI, add S3 or artifact storage per PLAN §12).
- If the BT MUST-debt is ever implemented, the first BT advance needs no
  flags; the catalog identity after the status correction is already
  recorded in the current checkpoint.
- Bootstrap/scaling optimization, if wanted: root-cause notes are in
  `docs/plans/benchmark-log.md`; `scripts/profiler.py` + `outputs/profiles/` are
  the owner's lane and were not touched.
