# How the data is checked

Synthetic data is only useful if you can trust it. This page describes the checks that
run on the generator and its output, and what each one protects you from.

The fast checks finish in under three minutes. A slower set covers full-scale runs.

## The layers of testing

| Layer | What it covers |
|---|---|
| **Unit tests** (`tests/engine/`, `tests/`) | The building blocks: the event calendar, random-number keys, IDs, file writers, each defect type, lifecycle rules, and checkpoints |
| **Model tests** (`tests/hospital/`, `tests/telehealth/`, `projects/dental_outpatient/tests/`) | Each organization on small configurations, 14 to 60 simulated days |
| **Integration tests** | The replay test below, run day by day in separate processes on a toy project, and on the real projects in the slow set |
| **Slow tests** (`-m slow`) | Full-scale realism checks, staffing sweeps, and 180- and 365-day runs |

## Does it replay exactly?

This is the strongest test of the design. It runs the same configuration three ways:

- **Run A:** 45 days in one go.
- **Run B:** the same 45 days, one day at a time, each in a *fresh* process that resumes from
  the saved checkpoint, as a daily scheduled job would.
- **Run C:** rebuild from day 20 and re-run days 20 to 45.

The test compares a fingerprint of every table in every batch across all three runs, for
the delivered files, the ground truth, the hidden traits, and the defect ledger. They
must match exactly. It also checks that a *different* seed changes at least 90% of the
event-table fingerprints, so the seed genuinely controls the output.

## Do the business rules hold?

The ground truth is checked against rules that any real organization would follow.

**Hospital**

- No bed is assigned to two patients at once.
- No patient is in two inpatient beds at the same time.
- Every admission follows a registration, and every discharge follows an admission.
- A bed is never assigned while it is dirty or being cleaned.
- Requests for beds are served first-come first-served within each priority level.
- No employee works two overlapping shifts.
- Capacity snapshots can be recomputed from the underlying events.
- Staffing cost matches the attendance hours exactly.

**Telehealth**

- No provider is double-booked (a released slot may be booked again).
- Every booked appointment met the hard constraints at the moment it was booked: the
  provider's state license, insurance network, and capacity.
- Every encounter belongs to a completed appointment.
- Payments follow insurer decisions.
- A slot changes status only through slot events, and the slot table agrees.
- Each waitlist entry leaves the waitlist at most once.

**Dental outpatient**

- No provider is double-booked, and every appointment sits inside time the provider published
  as bookable.
- A provider works at one clinic per day, even if they split their week between two.
- Every visit record belongs to a completed appointment, and missed or cancelled appointments
  produce no charges.
- Each procedure is performed by a role allowed to do it, such as a hygienist for a cleaning.
- Every charge balances to the cent: the charge, minus adjustments, minus payments applied to it,
  is never negative.
- Payments applied plus refunds never exceed the payment itself.

## No peeking at the future

Every delivered row's timestamps must be no later than the end of its batch. The only
allowed exceptions are plans that were *published* before the batch ended, such as an
elective surgery date, a posted shift, or an appointment slot. Hidden traits (latent
variables) must never appear in the delivered files.

This matters because a forecasting model trained on data that "knows the future" looks
great and fails in real use.

## Can the past be rebuilt?

The tests rebuild state at sampled moments from the event history and compare it to the
simulation's own record: the set of open appointment slots must match the simulation's
published-minus-booked history, and the hospital's census must rebuild from bed events.

## A simulated downstream user

A script plays the role of a data team using DuckDB. It follows the recipe in
[Reading the delivered files](../reference/landing-contract.md) exactly: wait for control records,
append events and remove repeats, merge entities by key in the right order, honor deletes,
use the latest snapshot, and skip replays. It then compares its result with `shd truth`.
With defects turned off the two match **exactly**.

## Does every problem have an explanation?

Every problem the checks find in the delivered files must match a row in the
[defect ledger](defects.md) for the same table. A problem with no ledger row fails the
check, because it points to a bug in the generator. The clean ground truth must pass
with zero errors.

Two rules keep that check fair:

- **A link to another table counts if its target was delivered in any batch so far,** not only
  in the batch being checked. A visit on day 200 can point to a clinic delivered on day 0.
- **Each key must be unique within its version.** A record that changes twice in one day
  arrives as two rows with the same key, told apart by `source_updated_at`. That is allowed. Two
  identical rows are not.

## Are the numbers realistic?

Key rates, such as occupancy, average length of stay, and no-show rate, are measured on
the engine and compared with target ranges. These checks run in the slow set. Fast
tests also confirm that a stress scenario moves things in the expected direction.
See [How realistic is it?](calibration.md).
