# How it works

This page explains what the generator does and why it is built this way. You do not
need to read any code to follow it.

## The big idea

Most fake-data tools fill spreadsheets with random values. This project does something
different: it **simulates the organization first**, then writes down the records that
its software would have produced.

That matters because real data has structure. A patient cannot be discharged before
they were admitted. A nurse cannot work two shifts at once. A bed cannot be assigned
while it is still being cleaned. Simulating the real process makes those rules hold
automatically, instead of trying to patch them in afterwards.

The clean simulation is always kept as the **ground truth**. The files that get delivered
are a second copy, with deliberate flaws added. Because the flaws are logged, you can
always check a downstream result against the right answer.

## The pipeline

```text
                                    Configure
┌───────────────────────────────────────────────────────────────────────────────┐
│ Describe the organization to simulate and the rules it follows                │
│ - Run file: which organization, which dates, which random seed                │
│ - Assumptions: every setting documented with units, source, and rationale     │
│ - Scenarios and defect rates: stress events, and how messy the output is      │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                     Simulate
┌───────────────────────────────────────────────────────────────────────────────┐
│ Step the organization forward one day at a time                               │
│ - Daily engine: morning tasks, the day's events in order, evening tasks       │
│ - Keyed randomness: each draw depends on its name, so any day replays exactly │
│ - Lifecycle rules: beds, visits, and claims move only through legal states    │
│ - Saved state: a checkpoint each day, so tomorrow starts where today ended    │
│ - Ground truth: the clean result, plus hidden traits like no-show tendency    │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                       Emit
┌───────────────────────────────────────────────────────────────────────────────┐
│ Turn the day's events into records from separate source systems               │
│ - Source systems: scheduling, admissions, workforce, finance, and so on       │
│ - Table types: events, entities, snapshots, and reference lists               │
│ - Timestamps: when something happened vs. when a system recorded it           │
│ - Formats: each system's native format, plus a Parquet copy of every file     │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                     Degrade
┌───────────────────────────────────────────────────────────────────────────────┐
│ Add the flaws real source systems have, leaving the clean copy intact         │
│ - Duplicates: repeated rows, re-sent days, and byte-identical replays         │
│ - Bad values: missing cells, mixed spellings and date formats, mismatched IDs │
│ - Timing: delayed, out-of-order, and late-arriving records, and corrections   │
│ - Structure: schema changes mid-stream and deliveries missing a table         │
│ - Rates: 13 defect types, each with its own configurable frequency            │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                      Verify
┌───────────────────────────────────────────────────────────────────────────────┐
│ Check the data holds together and explain every flaw found                    │
│ - Business rules: no double-booked beds, discharges follow admissions         │
│ - Reconciliation: every problem found traces to a logged defect, or is a bug  │
│ - No peeking: nothing is stamped later than the day it was delivered          │
│ - Replay test: the same seed gives identical files, even rebuilding old days  │
└───────────────────────────────────────┬───────────────────────────────────────┘
                                        │
                                        ▼
                                     Deliver
┌───────────────────────────────────────────────────────────────────────────────┐
│ Hand over the daily batches, the clean answers, and a record of it all        │
│ - Landing batches: one folder per day, marked complete by a control file      │
│ - Ground truth: the clean copy to check downstream results against            │
│ - Defect manifest: a ledger of every injected flaw, keyed by business ID      │
│ - Handoff report: what the data can and cannot support, with measured results │
│ - Run records: seed, settings fingerprint, record counts, and checksums       │
└───────────────────────────────────────────────────────────────────────────────┘
```

Stages 2 to 5 repeat for every simulated day. A daily job only has to run "yesterday",
and the saved state lets it pick up exactly where the last run stopped.

## One day at a time

The simulation moves forward in whole days. For each day the engine does three things,
in order:

1. **Morning tasks.** Things that happen at the start of a day: schedules are published,
   new patients arrive, and referrals come in.
2. **The day's events, in strict time order.** Each event, such as a patient being
   triaged or a visit ending, can schedule later events. Events are processed in a fixed
   order, so ties are always broken the same way.
3. **Evening tasks.** Things that wrap up a day: shifts close, appointments resolve, and
   claims move along.

There is no separate code path for "history". Building two years of data simply runs the
daily step about 730 times. That means the daily job and the historical build can never
drift apart.

## Randomness you can replay

Everything in the simulation involves chance: who arrives, who misses an appointment,
how long a stay lasts. The project uses a **keyed** approach to randomness.

Imagine every decision comes with its own set of dice, labeled by the decision: "patient
HPAT_00000042's length of stay" or "day 2025-03-14's emergency arrivals at facility 2".
The dice for each label are always rolled the same way. So the answer to a question
depends only on *which question it is*, never on how many other questions were asked
before it.

Two practical benefits follow:

- The **same seed gives the same data**, byte for byte.
- You can re-run any single day, or rebuild from an earlier day, and get identical
  results, without having to store the state of a random-number generator.

## Saved state

At the end of each day the world is saved as a **checkpoint**: the current tables
(patients in beds, open appointment slots, unpaid claims), the calendar of future events,
and some counters. Checkpoints are plain Parquet and JSON files you can open and inspect.

Because of checkpoints, tomorrow's run starts from today's saved state. That is how a
scheduled job can simulate one day at a time and still produce the same data as a
single long run.

## Rules that cannot be broken

Things in the simulation move through **lifecycles**: a bed goes from available to
occupied to dirty to cleaning and back to available. An appointment goes from booked to
completed, cancelled, or no-show. Each lifecycle lists the allowed moves. If the
simulation ever tries an illegal one, such as occupying a bed that is dirty, the run
stops with an error instead of quietly producing impossible data.

The [business process pages](../processes/hospital_system.md) draw every lifecycle.

## What a hospital day looks like

- **Start of day:** publish the nurse roster four weeks ahead (on Thursdays), draw how many
  patients will arrive at each emergency department by hour, book elective surgeries,
  process employee callouts, and take a capacity snapshot at each shift change.
- **During the day:** patients are triaged and rated for severity. Those who wait too long
  may leave without being seen. Admitted patients take a bed in order of priority and
  arrival, and if no bed is ready they board in the ED. Once medically ready, a patient
  works through any discharge barriers, then leaves, and the cleaning crew resets the bed.
- **Night shifts** that end at 07:00 are recorded on the day they end, so every record
  belongs to the right batch.

## What a telehealth day looks like

- **Start of day:** publish a rolling window of open appointment slots, draw new referrals
  for each state, and move intakes forward (people finish or drop out of the sign-up steps).
- **During the day:** each open request is matched against providers who hold a license
  in the patient's state, are in-network with their insurance, and have an open slot. The
  top candidates are offered, the patient accepts (or not), and the visit is booked.
- **End of day:** today's appointments resolve as completed, cancelled, or no-show.
  Completed visits open an encounter and an assessment, and may trigger a follow-up. Billing
  claims move through insurer decision, weekly payment notices, and write-offs.

## Delivery

Each day's output is a **batch**: a set of files per source system. A batch is only
marked complete by a small **control record** written *after* all the data files, so a
reader can always tell a finished batch from one that is still being written.

Delivery details, including how to load the files correctly, are in
[Reading the delivered files](../reference/landing-contract.md).

## Ground truth and flaws

The `ground_truth/` folder mirrors the delivered data without flaws, and adds hidden
traits (called **latent variables**) such as a patient's no-show tendency. Latent
variables never appear in the delivered files, so downstream analysts cannot peek at
them.

Flaws are added day by day from the same keyed randomness. Some flaws, such as a record
that arrives three days late, need to be remembered across days, so a small queue of
pending late deliveries is saved in the checkpoint too. The ledger of flaws is always
written, even when there are none. See [Deliberate flaws](defects.md).

## Under the hood (for contributors)

| Idea on this page | Where it lives | Design record |
|---|---|---|
| Daily step | `common/engine/engine.py` | [ADR-001](../adr/0001-day-stepped-engine.md) |
| Event ordering | `common/simulation/kernel.py` | [ADR-002](../adr/0002-event-kernel.md) |
| Keyed randomness | `common/simulation/rng.py` | [ADR-003](../adr/0003-keyed-randomness.md) |
| Saved state | `common/engine/state.py`, `checkpoint.py` | [ADR-004](../adr/0004-persisted-state.md) |
| Times and dates | `common/engine/clock.py` | [ADR-005](../adr/0005-time-model.md) |
| Delivery format | `common/contract/`, `common/exporters/batch_writer.py` | [ADR-006](../adr/0006-landing-contract.md) |
| Ground truth and hidden traits | `common/engine/truth.py` | [ADR-007](../adr/0007-ground-truth-latent.md) |
| Lifecycle rules | `projects/<name>/model/lifecycles.py` | [ADR-008](../adr/0008-lifecycle-state-machines.md) |
| Flaw injection | `common/defects/` | [ADR-012](../adr/0012-defects-per-batch.md) |
| Command-line tool | `scripts/shd.py`, `common/engine/runner.py` | [ADR-011](../adr/0011-run-config-and-cli.md) |
