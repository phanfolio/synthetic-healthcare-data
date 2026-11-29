# What it is and is not

An honest account of what this generator can and cannot do. Read this before using the data
for anything beyond building and testing pipelines.

## The short version

| It is | It is not |
|---|---|
| A realistic *source of messy operational data* for building and testing | A source of real-world statistics |
| Internally consistent: keys match, timelines make sense, rules hold | Calibrated against real hospitals or practices |
| Repeatable: the same seed gives the same data | A clinical simulation |
| Honest about its flaws: they are logged | Complete: some tables are not built yet |

## The numbers are educated guesses

Every behavioral setting is tagged with where it came from (see
[Configuration](../reference/configuration.md#where-each-number-comes-from)). As of this
version, **no setting is tagged empirical**. The list of public sources we planned to use, in
the [data sources](../source-registry.md) page, records every one as *not yet retrieved*, and the
realism ranges in [How realistic is it?](calibration.md) are measured on the model itself and
labeled hypothetical.

What this means for you:

- Rates such as no-shows, readmissions, and denials are plausible but not measured from real data.
- Do not publish conclusions about real healthcare based on this data.
- Closing the gap needs a human to accept the data-use agreement for the hospital discharge
  statistics (HCUP), and to import Census and BLS summaries. The download hooks are prepared.

## Clinical content is simplified

- Diagnosis codes are illustrative mental-health codes mapped from the reasons patients give at intake.
- Medications carry no dosing.
- Assessment scores follow a hidden severity-and-response model, not clinical guidelines.
- A realistic-patient-history generator (Synthea) can be plugged in, but a built-in fallback is used by
  default. With the Synthea program supplied, it adds prior history only.

## Simplifications in the hospital model

- All facilities share one time zone (America/Chicago).
- There are no direct admissions. Every inpatient arrives through the ED or the elective schedule.
- ED spaces are modeled as the ED bed count, and ED beds are not cleaned between patients (inpatient beds are).
- Some tables are defined but not generated yet: observation stays, procedures, outpatient
  referrals and appointments, the general ledger, and agency invoices.

## Simplifications in the telehealth model

- Florida is treated as Eastern time and Texas as Central time.
- All systems share one set of internal IDs. Separate ID formats per system, with a crosswalk, are not built.
- Marketing tables are defined but not generated yet.
- Providers leaving or joining is handled as a scenario. The credentialing lag is recorded, but it does
  not depend on how many credentialing staff there are.

## Known gaps

### Telehealth billing tables

Claims are delivered as a verified **series of events**: submitted, adjudicated, paid or denied,
corrected, resubmitted, written off, with weekly payments per insurer. The full billing *tables* (claims
and claim lines, patient statements, patient payments, refunds), the prior-authorization wait flow,
dated insurance coverage, and treatment plans are not built. This was a deliberate decision,
signed off by the project owner. The data dictionary marks these tables as planned, and the query for
business question 8 spells out what it needs. See [Questions the data can answer](../guides/business-questions.md).

### Speed

Full builds are slower than the targets set at the start: about 37 minutes for the hospital against a
10-minute goal, and about 23 minutes of computing time for telehealth against a 5-minute goal.
Scaling is also steeper than hoped. Daily runs, which are the everyday workflow, are well within budget.
See [Benchmarks](../reference/benchmarks.md).

### Realism ranges that are missed

A few measured rates fall just outside their target ranges, and the reasons are written up in
[How realistic is it?](calibration.md). The most visible is telehealth appointment-slot
utilization, which is much lower than a real practice's.

## Possible future work

- Import real reference statistics (Census, BLS wages, hospital characteristics) to replace guesses.
- Build the telehealth billing tables.
- Speed up full builds, for example by capping how many candidate providers each request examines.
- Per-system ID formats with a patient crosswalk, and marketing tables.
- A dbt project that consumes the landing files. This is deliberately out of scope for the generator.
