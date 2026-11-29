# Known limitations and future work

Honest accounting of what this generator is and is not (SPEC §27).

## Provenance status

Every behavioral parameter is tagged in the assumption sidecars
(`projects/<p>/config/assumptions.yaml`). As of this run **no parameter is
empirical**: the source registry (`docs/source-registry.md`) records every
SPEC §4 source as not-retrieved, and the calibration bands remain
`hypothetical` (see docs/calibration.md for the measured values and the
mechanism analysis). HCUP-based ALOS/readmission verification requires the
owner to accept the DUA (stop-and-ask); BLS/Census imports are prepared
for but not executed.

## Clinical simplification

Clinical content is simplified by design (SPEC §2): diagnosis codes are
illustrative F-codes mapped from intake concerns; medication classes carry
no dosing; assessments follow a latent severity/response model, not a
clinical guideline engine. Synthea import (ADR-013) is implemented with the
fallback as the default; with a jar (manual, checksum-verified),
`external_history` supplies prior history only.

## Model simplifications (documented, per project)

Hospital:
- All facilities share one home timezone (America/Chicago, MVP per ADR-005).
- Direct admits are not modeled; every inpatient arrives via the ED or the
  elective schedule.
- ED "spaces" are modeled as the ED bed count; ED bed turnover is not
  cleaned between ED patients (inpatient turnover is).
- S-priority entities remain `planned` in the catalog: observation,
  procedure, ambulatory referrals/appointments, GL extract, agency invoices.

Telehealth:
- State→zone mapping collapses FL→ET and TX→CT (documented in ADR-005).
- Shared internal IDs in MVP (D-6): per-system namespaces plus a crosswalk
  remain COULD (M5-6).
- Marketing entities (SPEC §7G, D-8) remain `planned` (SHOULD).
- Provider departures/onboarding waves are config scenarios; the credentialing
  lag is emitted but not capacity-constrained by credentialing staff.

## Calibration residuals

docs/calibration.md records the final measured band values, including the
occupancy/LWBS/elective-cancel tension at the 60-day window and the
censored readmission measure; the 365-day slow run is the binding check.

## Future work

- The telehealth **MUST-debt** (deferred 2026-11-29 with the owner's
  sign-off, after the Talkiatry application was withdrawn): the billing
  entity tables (`claim`, `claim_line`, `patient_statement`,
  `patient_payment`, `refund`, incl. the cent-level charge-reconciliation
  AC), the `authorization` wait flow, effective-dated `patient_coverage`,
  and `treatment_plan`. All are catalog `planned`, the data dictionary
  says so, and `validation/business_questions/behavioral_telehealth/q08_denials_by_plan.sql`
  documents exactly what it needs. The claims **event** lifecycle
  (submitted → adjudicated → paid/denied → corrected → resubmitted →
  write-off, weekly per-payer remits) is delivered and verified.
- Registry-backed calibration imports (Census ACS shares, BLS OEWS wages,
  CMS hospital characteristics) with `scripts/reference/` downloaders.
- Bootstrap and scaling performance: the §9.6 budgets for full
  bootstraps (≤ 10 min hospital / ≤ 5 min telehealth) and per-doubling
  scaling (≤ 2.5×) are missed (measured 36:56, ≈ 23 min, 3.25×/3.76×) —
  recorded with root-cause notes in `docs/benchmarks.md`. Daily advances
  and per-checkpoint sizes are within budget.
- Per-system ID namespaces + `mpi_crosswalk` (M5-6 COULD).
- Marketing attribution entities (SPEC §7G).
- A dbt project consuming the landing contract (out of scope per SPEC §29).
