# Business questions

SPEC §6 (telehealth) and SPEC §12 (hospital) mapped to the queries `shd
report` computes and where each input lives. Every query runs over landing
data with the documented cleaning recipe (landing-contract.md); the report
writes the measured value, not an assertion.

## Telehealth (SPEC §6)

| Q | Question | Computed from | Pass criterion |
|---|---|---|---|
| 1 | State demand vs capacity mismatch | `slot` (published/booked by provider home state), `referral` per state | utilization spread (§6.T.4) |
| 2 | Intake funnel friction | `intake_event` abandonment by step and source | abandonment varies by step/source |
| 3 | Scheduling delay factors | `scheduling_request` → `appointment` wait days by state/plan/service | wait medians differ |
| 4 | License/network restrictions | `routing_decision` zero-candidate reasons by state/plan | non-zero, varying |
| 5 | Provider utilization | booked ÷ published by provider | IQR ≥ 0.15 |
| 6 | Cancel/no-show/attrition factors | `appointment_event` by lead-time bucket, prior no-shows | rates differ by bucket |
| 7 | Matching and continuity | `routing_candidate.same_provider`, follow-up continuity by `policy_version` | continuity differs by version |
| 8 | Denials by plan and service | `claim` + `claim_event` — **deferred**: claims ship as events without a plan link; the honest overall proxy (first-pass denial rate) is in [calibration](calibration.md) and the SQL states its dependency | max ÷ min ≥ 2× once the claim tables land |
| 9 | Delayed/reduced reimbursement | days-to-pay and paid ÷ allowed by payer | variation present |
| 10 | Algorithmic matching inputs | `routing_candidate` + `appointment_offer` pairs per decision | pairs reconstructable |

## Hospital (SPEC §12)

| Q | Question | Computed from | Pass criterion |
|---|---|---|---|
| 1 | Throughput bottlenecks | `adt_event` boarding hours by department/hour | boarding > 0, peaks identifiable |
| 2 | Capacity pressure | `capacity_snapshot` occupancy by department-day | days > 0.95 exist |
| 3 | 7-30 day volumes | daily arrival series (no truncation, seasonality) | series complete |
| 4 | Demand vs staffing | over-capacity shifts vs callouts | correlation present |
| 5 | Prolonged stays | LOS tail vs barrier types | association present |
| 6 | Discharge/transfer delays | barrier resolution, transfer waits | measurable |
| 7 | Facility utilization spread | occupancy by facility | spread ≥ 0.10 |
| 8 | Readmissions | 30-day rate by department | in band; varies |
| 9 | Cost of inefficiency | OT/agency cost vs over-capacity shifts | rises together |
| 10 | Staffed-bed allocation inputs | requirements, qualifications, float pool, budgets | present for every unit |
| 11 | Governed metrics | FK resolution across systems on ground truth | 100% |

## How to run

The generated `outputs/<p>/HANDOFF.md` (from `shd report`) carries the
computed sections ("What the data supports" / "does NOT support") plus the
reconciliation and consumer-emulation results that back each claim.
