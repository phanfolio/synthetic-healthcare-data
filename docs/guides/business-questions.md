# Questions the data can answer

The data was designed around the real questions an analytics team at each organization
would ask. This page lists those questions, which tables answer them, and how we know the
data can answer them.

Every question has a ready-made SQL query in `validation/business_questions/`. The command
`shd report` runs them over the delivered files, cleans the data the way
[Reading the delivered files](../reference/landing-contract.md) describes, and writes the **measured
result** (not an assertion) into `outputs/<project>/HANDOFF.md`. That report has two
sections: "What the data supports" and "What the data does NOT support".

## Behavioral telehealth

| # | Question | Where the answer comes from | What counts as a pass |
|---|---|---|---|
| 1 | Where does demand outrun capacity, by state? | Published and booked slots by provider home state, against referrals per state | Booking rates differ noticeably between states |
| 2 | Where do new patients drop out of sign-up? | Intake step events by step and referral source | Drop-out varies by step and source |
| 3 | What delays getting an appointment? | Time from scheduling request to appointment, by state, plan, and service | Median waits differ |
| 4 | How do licenses and insurance networks limit access? | The reasons a request found no provider, by state and plan | Non-zero and varying |
| 5 | Which providers are under- or over-used? | Booked slots divided by published slots, per provider | A wide spread between providers |
| 6 | What drives cancellations and no-shows? | Appointment events by how far ahead the visit was booked, and prior no-shows | Rates differ by lead time |
| 7 | Does matching affect continuity of care? | Whether follow-ups see the same provider, by matching-policy version | Continuity differs by version |
| 8 | Which plans and services have the most denials? | Claim events | **Not yet answerable** (see below) |
| 9 | Which payers pay late or pay less? | Days to payment and paid amount versus allowed amount, by payer | Variation exists |
| 10 | Can a matching algorithm be rebuilt from the data? | Every candidate provider and every offer for each decision | The inputs to each decision can be reconstructed |

!!! warning "Question 8 is deferred"
    Claims are delivered as a series of events without a link to the insurance plan, so
    denials *by plan* cannot be measured yet. The overall first-pass denial rate is
    available as a proxy. The full billing tables are on the
    [limitations](../concepts/limitations.md) list. The query file states exactly what it needs.

## Hospital system

| # | Question | Where the answer comes from | What counts as a pass |
|---|---|---|---|
| 1 | Where are the throughput bottlenecks? | Hours patients board in the ED, by department and hour | Boarding happens and its peaks are identifiable |
| 2 | When is capacity under pressure? | Capacity snapshots, occupancy per department per day | Some days run above 95% |
| 3 | What will the 7 to 30 day volume be? | The daily arrival series, including seasonality | The series is complete, with no truncation |
| 4 | How does demand compare with staffing? | Shifts that run over capacity, against callouts | The two are correlated |
| 5 | What causes prolonged stays? | The long tail of length of stay, against discharge-barrier types | An association exists |
| 6 | Where do discharge and transfer delays come from? | Time to resolve each barrier, and transfer waits | Delays are measurable |
| 7 | How uneven is facility use? | Occupancy by facility | At least a 10-point spread |
| 8 | What are the readmission rates? | The 30-day rate, by department | Within a realistic band, and varies by department |
| 9 | What does inefficiency cost? | Overtime and agency cost against over-capacity shifts | They rise together |
| 10 | What inputs does a staffed-bed allocation model need? | Staffing requirements, qualifications, the float pool, and budgets | Present for every unit |
| 11 | Are the metrics governed consistently? | Whether keys resolve across all source systems | 100% of keys resolve in the clean data |

## Dental outpatient

| # | Question | Where the answer comes from | What counts as a pass |
|---|---|---|---|
| 1 | Which locations miss target, and why? | `location_target` vs `procedure_performed` (gross production), `payment` − `refund` (net collections), `encounter` (completed visits), and `appointment_request` (new patients), rolled up via `facility_region_assignment` (SCD2) | Attainment and collection ratios vary across locations and regions (with the South-region decline discoverable) |
| 2 | Are schedules full and providers productive? | `provider_availability` (published clinical vs cancelled time), `appointment` (booked and completed minutes, `BRK`/`CXP`/`CXO`/`RSC`), `encounter`, and `procedure_performed` (rendering provider attribution) | Fill rate, utilization, production per hour, production per chair, and visits per provider-day are computable by role (`dentist` vs `hygienist`) |
| 3 | How much diagnosed treatment never gets scheduled? | `treatment_plan` and `treatment_plan_item` (`presented` → `accepted`/`declined` → `scheduled` → `completed`, with `estimated_fee_cents` and `estimated_patient_cents`) | Case acceptance rate varies with patient out-of-pocket cost and unscheduled accepted backlog ($) is positive |
| 4 | Are patients returning for hygiene? | `recall` (`pending` → `scheduled` → `completed` / `lapsed`, 182-day interval linked via `origin_appointment_id` and `scheduled_appointment_id`) | Recall completion and lapse rates are measurable over due cohorts |
| 5 | Where is money stuck or lost? | `procedure_performed` (gross charge), `claim` and `claim_line` (submitted/adjudicated timestamps, denials by reason and payer class), `adjustment` (`contractual`, `denial_write_off`, `small_balance_write_off`, `courtesy`), `payment`, `payment_allocation`, and `refund` (`patient_overpayment`) | Per-line open balance reconciles in exact integer cents (`gross - adjustments - allocations >= 0`) and supports 0–30 / 31–60 / 61–90 / 90+ day A/R aging and payer lag analysis |
| 6 | How do new locations ramp up? | `facility` (`planned` → `open`, `opening_date`, `operatory_count`), `provider` and `provider_facility_assignment` (initial lean staffing + month-4 top-up), and `location_target` (`FY…-v1.1` budget amendments) | Stonebridge and Timber Creek ramp from opening through steady state |
| 7 | Is the front desk converting demand into visits fast enough? | `appointment_request` (`booked` vs `no_acceptable_slot`, `earliest_date`, `first_available_date`, `channel`, `is_new_patient`, `treatment_plan_id`) | Request-to-booking conversion, unmet demand, and days-to-first-available are measurable by location and visit type |

See [How realistic is it?](../concepts/calibration.md) for how close the numbers are to real-world
ranges. Not every measured result sits inside its target band, and the report says so.
