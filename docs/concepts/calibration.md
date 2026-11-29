# How realistic is it?

**Calibration** means adjusting a simulation's settings until its output looks like the real
world. This page shows how close the generated data is to realistic ranges, which results are
outside them, and why.

!!! warning "Targets are hypotheses"
    The target ranges below are **hypothetical**. They are reasonable ranges for a hospital or
    a telehealth practice, but they were not measured from real data (see
    [What it is and is not](limitations.md)). "In range" means the model matches *our* targets,
    not that it matches reality.

All values are measured on the delivered data, with the flaws turned off, so they are not
affected by deliberate defects.

## Hospital

The delivered hospital data covers 732 days. **7 of 9 measures are in range.**

| Measure | What it means | Measured | Target | Result |
|---|---|---|---|---|
| Average inpatient stay | Days a patient spends in a bed | 5.53 days | 4 to 7 | In range |
| Time to leave once medically ready | Median hours from "ready" to departure | 7.04 hours | 4 to 12 | In range |
| Bed turnover | Median hours to clean and reset a bed | 1.04 hours | 0.5 to 2 | In range |
| ICU occupancy | Share of ICU beds in use | 89.6% | 75% to 90% | In range |
| Inpatient occupancy | Share of inpatient beds in use | 91.4% | 75% to 90% | **Just above** (by 1.4 points) |
| Left without being seen | Share of ED patients who leave unseen | 2.1% | 1% to 5% | In range |
| Elective surgeries cancelled for no bed | Share of planned stays cancelled | 2.7% | 0.5% to 5% | In range |
| 30-day readmission | Share of patients back within 30 days | 13.9% | 10% to 18% | In range |
| ED boarding | Median hours an admitted patient waits in the ED | 0.0 hours | 1 to 6 | **Below** |

### What the two misses mean

Occupancy and ED boarding are really one problem seen twice. At the arrival rates that keep
walkouts and cancellations in range, the ED is not crowded enough for most admitted patients to wait
(over half find a bed immediately), yet inpatient occupancy is slightly high. Raising arrivals enough to
make boarding common pushes walkouts back over their limit. Rather than over-tune, the model keeps
the balance and documents it. Winter weeks, when demand is higher, still show about 4 hours of boarding.

### Two discoveries along the way

1. **The ED is a second capacity limit.** Treated patients and boarders both take ED spaces, so the
   ED can choke admissions before inpatient beds run out. Modeling this made the realistic chain
   of events work: demand, then full beds, then boarding, then ED crowding, then walkouts.
2. **Boarding needs fewer staffed beds than physical beds.** If every physical bed always has a
   nurse, an admitted patient always finds a bed. Staffing 88% of physical beds is what makes boarding
   appear at realistic occupancy, as it does in real hospitals.

## Telehealth

The delivered telehealth data covers 367 days.

| Measure | What it means | Measured | Target | Result |
|---|---|---|---|---|
| No-show rate | Share of visits missed without notice | 13.8% | 10% to 20% | In range |
| Cancellation rate | Share of visits cancelled | 14.2% | 10% to 20% | In range |
| Intake drop-out | Share who abandon the sign-up steps | 14.4% | 15% to 35% | **Just below** (by 0.6 points) |
| Appointment-slot use | Booked slots divided by published slots | 15.1% | 70% to 90% | **Well below** |
| First-pass denial rate | Share of claims denied on first submission | 9.2% | no target | A proxy only |
| Denial spread across plans | Highest plan rate divided by lowest | not measurable | at least 2x | Deferred |

### What the misses mean

- **Slot use is low by design.** The practice publishes a rolling 56 days of open slots, roughly
  78,000 open at any moment, far more than the starting patient panel books. Fitting slot use to
  70 to 90% would have meant a much larger panel and would have made the no-show and cancellation
  rates unrealistic. The model keeps the realistic behavior and reports slot use as it is. This
  matters for the question about demand versus capacity: capacity is plentiful in this data.
- **Denial spread cannot be measured yet.** Claims are delivered as events with no link to the
  insurance plan, so denials by plan need the billing tables, which are not built. An earlier version
  of the calibration script reported a hard-coded value for this measure. It was removed because
  it was not a real measurement. The configured per-plan denial rates differ by about 3 times by
  construction, but that is a setting, not a result.

## How the calibration was done

For the hospital, the arrival rate that produces a target occupancy comes from a standard
queueing result called **Little's law**: the average number of patients in the system equals the
rate they arrive times how long they stay. The calibration script uses it to set the starting
rates, then adjusts them in rounds and re-measures. For telehealth, the script solves for the
patient panel size that fills a target share of the published slots.

Values were measured over short windows first (60 days for the hospital, 45 for telehealth), then
confirmed on the full delivered runs above. Readmission needs the longer run, because a short
window cannot see readmissions that happen after it ends.

The full round-by-round log, including bugs the calibration uncovered and fixed, is in the
[calibration log](../plans/calibration-log.md). The final settings are in
`projects/hospital_system/config/calibrated.yaml`.

## Final bootstrap verification

The two tables above are the "Final bootstrap verification" measurements on the delivered data, taken
after the readmission repair and the rate adjustments described in the calibration log.
