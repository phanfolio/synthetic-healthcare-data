# Benchmarks

Measured with `scripts/bench.py` on the owner's laptop (Apple M1, macOS).
Numbers below are verbatim script output; never quote benchmark numbers from
memory (PLAN rule 0.2.3).

## Before (M0-6, legacy one-shot pipelines, 2026-11-28)

Historical: the legacy one-shot pipelines and the `--suite before` option
were retired, so these numbers can no longer be reproduced; they are kept as
the recorded baseline.

```
project                  profile        seconds         rows
behavioral_telehealth    100/10k           9.23      2040134
behavioral_telehealth    200/20k          32.00      4054886
behavioral_telehealth    400/40k        FAILED (see below)
hospital_system          default           7.76      5341038
```

- `behavioral_telehealth 400/40k` **crashes**: the legacy scheduler emits a
  DST-gap datetime (`2024-03-10 02:37:52 America/New_York`, spring-forward) in
  an undeclared `appointment_slot.released_at` column; the frame builder's
  gap normalization only covers catalog-declared columns, so Polars rejects
  the value: `ValueError: The datetime ... contains an incompatible timezone`.
  This is a pre-existing legacy defect (identical code before the M0
  refactor), recorded rather than fixed because M4 replaces the scheduler.
- Doubling 100/10k → 200/20k costs **3.46×** wall time (9.23 → 32.00 s),
  already above the PLAN §9.6 budget of ≤ 2.5× per doubling; the "after"
  engine must beat this.

### Whole-codebase profile (before; measured 2026-11-28, `outputs/profiles/PERFORMANCE.md`)

A parallel profiling pass (cProfile + line_profiler, artifacts under
`outputs/profiles/`, reproduced via `scripts/profiler.py`) pinned the
bottleneck to the legacy telehealth scheduler's slot scan:

| scale (providers/patients) | `generate` | `_find_slot` self | × per doubling |
|---|---|---|---|
| 100 / 10k | 19.9 s | 11.2 s | — |
| 200 / 20k | 84.4 s | 51.9 s | 4.25× |
| 400 / 40k | 341.6 s | 217.3 s | 4.05× |

Root cause (per the profile): the pointer cache never advances past slots
rejected for effective-date reasons, so each request rescans the same
permanently-ineligible slots — O(patients × providers); 432.7M
`datetime.date()` calls at 400/40k. Hospital ADT, validation, export and
defect injection were all verified fine (< 5% combined).

**Folded into the plan:** these numbers are the binding "before" evidence for
M4-4 (the scheduler rewrite on the day-stepped engine with **indexed
availability**: per-provider open-slot structures seeked by instant, slot
dates cached once, per-request rejection counts instead of per-slot set
accumulation) and for the M8-3 scaling budget test (each doubling ≤ 2.5×;
400/40k bootstrap in the tens-of-seconds range).
- `hospital_system` default runs with the known N-2 truncation
  `RuntimeWarning` (patient pool exhausted; occupancy 0.151 vs the 0.70
  target — PLAN §1.2).

## After (M8-3, live-forward engine, measured 2026-11-29)

`uv run python scripts/bench.py` (the engine suite, formerly `--suite after`; idle machine, final code):

```
project                  profile        seconds         rows
hospital_system          daily-advance      0.45            0
behavioral_telehealth    daily-advance      0.55            0
behavioral_telehealth    100/10k-30d     120.91            0
behavioral_telehealth    200/20k-30d     392.81            0
behavioral_telehealth    400/40k-30d    1476.79            0
```

Bootstrap wall times (from the final delivery runs, recorded verbatim):
hospital 24 mo **36:56** (idle machine); telehealth 12 mo + warm start
**56:24** at 42% CPU (contended; ≈ 23 min single-thread user time). The
`daily-advance` rows time a no-op resume on the delivered states.

### Verdicts against the §9.6 budgets

| Budget | Target | Measured | Verdict |
|---|---|---|---|
| Daily `advance` per project | ≤ 10 s | 0.45-0.55 s no-op; ~2.7 s (BT) / ~5.2 s (HS) per real day | **met** |
| Checkpoint size | ≤ 200 MB per project | ~35 MB/day checkpoint (BT 29 MB meta + calendar); retained 14-day state dir 397 MB BT / 61 MB HS | **per-checkpoint met; retained-dir over** |
| Telehealth scaling | each doubling ≤ 2.5× | 100→200: **3.25×**; 200→400: **3.76×** | **miss — recorded as a deviation (M8-3)** |
| Hospital bootstrap (24 mo) | ≤ 10 min | 36:56 | **miss — recorded as a deviation** |
| Telehealth bootstrap (12 mo + warm start) | ≤ 5 min | ≈ 23 min effective | **miss — recorded as a deviation** |

- The scaling improvement over the legacy's 3.46×-and-crashing scheduler is
  real (400/40k completes, DST-correct, deterministic) but superlinear at
  ~O(n^1.8): routing candidate fan-out grows with the panel, so demand
  scaling compounds with per-provider slot-horizon scans. Getting under
  the 2.5× budget likely needs candidate fan-out capped per request
  rather than per provider.
- Bootstrap cost is dominated by per-day Python event-loop overhead at
  732/367 day boundaries plus the warm-start panel; a profile of the
  hospital day loop is the owner's lane (`scripts/profiler.py` +
  `outputs/profiles/` are the owner's parallel work and were not touched).
- These misses do not affect correctness or the daily-advance workflow
  the engine exists for: once bootstrapped, each day is seconds and every
  replay is byte-identical.
