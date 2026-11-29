# Architecture

The generator implements a **live-forward, day-stepped simulation engine**
(ADR-0001): bootstrap is the same code path as the daily job, and the two
simulated organizations are produced by replaying `advance_one_day` from a
persisted, inspectable state.

```
                    ┌───────────────────────────────────────────┐
                    │  scripts/shd.py (CLI, ADR-0011)          │
                    │  init / advance / rebuild / status        │
                    │  validate / truth / docs / report        │
                    └───────────────┬───────────────────────────┘
                                    │
                    ┌───────────────▼───────────────────────────┐
                    │  common/engine/runner.py                  │
                    │  catch-up loop, batch writing, manifests   │
                    └───────┬───────────────────────┬───────────┘
                            │                       │
              ┌─────────────▼─────────┐   ┌─────────▼─────────────┐
              │ common/simulation/   │   │ common/exporters/     │
              │ kernel.py (calendar)  │   │ batch_writer.py       │
              │ EventCalendar: total  │   │ native + parquet twin, │
              │ order (at,prio,seq)   │   │ control record LAST   │
              └─────────────┬─────────┘   └─────────┬─────────────┘
                            │                       │
              ┌─────────────▼─────────┐   ┌─────────▼─────────────┐
              │ SimState (ADR-004)    │   │ landing/ + ground_truth│
              │ tables + calendar +   │   │ + latent + defects     │
              │ counters + meta       │   │ (§5.1 layout)          │
              └───────────────────────┘   └────────────────────────┘
```

## The engine core

- **Day-stepped** (ADR-0001): `Engine.run_day(state, day)` runs day-start
  hooks, pops all due calendar events in total `(at_us, priority, seq)`
  order (ADR-0002), then day-end hooks. Bootstrap is N calls; the daily job
  is one call. There is no separate historical path.
- **Serializable state** (ADR-0004): `SimState` = dict-backed tables +
  `EventCalendar` + counters + meta, persisted as Parquet + JSON
  checkpoints. No pickle; no RNG state (all randomness is keyed, ADR-0003).
- **Keyed randomness** (ADR-0003): every draw comes from
  `RNGManager.keyed(name, *key)`, so outcomes depend only on the key, never
  on draw order. A test greps engine/model code for `.stream(` and fails
  on any match.
- **Lifecycle enforcement** (ADR-008): mutable entities have declared
  `LifecycleMachine`s; handlers change status only via `ctx.transition`,
  and illegal transitions raise in ground truth.

## The landing contract (ADR-006)

Each catalog entity declares a `load_class` (`event`, `entity`, `snapshot`,
`reference`). Every landing row carries `_batch_id`, `_delivery_seq`,
`_extracted_at`; entity rows carry `_op` and full images. Batches are
partitioned by delivery date and closed by a control record written **last**
(`_SUCCESS` semantics). The full contract lives in
[landing-contract.md](landing-contract.md).

## Ground truth and defects (ADR-007/012)

`ground_truth/` mirrors landing without defects and adds `latent/` (hidden
variables) and `scenarios/`. Defects are injected per batch from keyed
randomness, with a stateful deferral queue (late arrivals, cross-batch
inversions) persisted in the checkpoint. The manifest (§5.6.3) is always
written, and validation reconciles every landing finding to a manifest row.

## The day-stepped hospital (M3)

Day start: publish next week's roster (Thursdays, 4 weeks ahead), draw
Poisson ED arrivals per facility with hourly profile, book electives,
process callouts with float/overtime/agency fills, snapshot capacity at
shift boundaries. Events: triage (ESI), LWBS hazard while unroomed, ED
outcome (admit decision holds the ED space — boarding), bed assignment FIFO
within priority over the compatible/staffed index, medically-ready →
barriers → discharge order → departure, EVS cleaning queue. Night-shift
completions post on the day they end (clock-out at 07:00 lands in the next
batch), keeping every `recorded_at` inside its batch window.

## The day-stepped telehealth (M4)

Day start: publish the rolling slot horizon (indexed per provider — the fix
for the legacy scheduler's quadratic scan), draw per-state referrals,
advance intakes (step hazards; eligibility API with error/timeout), route
open requests against effective-dated licenses/network/capacity with top-K
candidates, offer, accept (latent model), book. Day end resolves today's
appointments (no-show/cancel/complete), opens encounters, assessments,
follow-up recommendations that drive the next request, and walks claims
through adjudication → remits (weekly per payer) → write-offs.
