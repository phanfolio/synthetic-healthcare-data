# Synthetic Healthcare Data

**Realistic, made-up healthcare data, built to be a little messy on purpose.** Three pretend healthcare
organizations are simulated one day at a time, and the records their software would produce are
delivered as dated files, with the flaws real systems have: duplicates, blanks, and late records.

Nobody in this data is real. Every patient, provider, and hospital is invented.

## Why it exists

- **Real patient data** is protected by privacy law and very hard to get.
- **Randomly generated spreadsheets** are easy to get but not useful: the rows do not relate to each
  other, nothing follows a believable timeline, and everything is suspiciously clean.
- **This project** simulates how the organizations actually run, so the data hangs together, and it
  keeps the clean answer so you can check your own pipeline against it. Think of it as a flight
  simulator for data teams.

```
 Configure  ──►  Simulate daily  ──►  Emit source-system files  ──►  Add flaws  ──►  Verify  ──►  Deliver
 run file        saved state          one set per system              ledger kept      checks        batches + clean copy
```

## The three organizations

| | Hospital system | Behavioral telehealth | Dental outpatient |
|---|---|---|---|
| **What it is** | Three hospitals with about 530 beds in total | An outpatient mental-health practice that sees patients by video in five states | 17 general-dentistry clinics in five regions of one Texas metro area |
| **What happens** | Emergency visits, admissions, bed assignments, discharges, staffing, and costs | Patients sign up, get matched with a provider, book, attend or miss the visit, and the practice bills insurance | Patients come back for cleanings, get exams and treatment plans, book fillings and crowns, and pay part of each bill while insurance pays the rest |
| **Delivered so far** | About two years of daily data | About one year of daily data, 100 providers, and roughly 15,000 patients | About 18 months of daily data |

## Design in one minute

| Idea | What it means for you |
|---|---|
| **Simulate first, then record** | The organization is simulated, and the records are derived from it. Timelines, keys, and business rules hold automatically |
| **One day at a time** | Building history and running the daily job use the same code, so they never drift apart |
| **Same seed, same data** | Every random choice is tied to a name, so any day can be replayed exactly |
| **Clean copy always kept** | The ground truth is stored separately from the delivered files and is never changed |
| **Flaws are logged** | Every duplicate, blank, and late record is in a ledger, so you can check what your pipeline caught |
| **Delivered like a real feed** | Daily batches, each marked complete by a control file, in the system's native format plus Parquet |
| **Honest about its limits** | The numbers are educated guesses, not real statistics. See [What it is and is not](concepts/limitations.md) |

## Where things stand (2026-11-29)

Both projects have been generated through 2026-12-01 and checked.

- **Hospital:** 732 days of data across 3 facilities, including a planned bed-maintenance closure
  announced weeks ahead, and 56,639 injected flaws.
- **Telehealth:** 367 days of data, 100 providers, a 15,187-patient starting panel, and 84,717
  injected flaws.
- **Checks:** with the flaws turned off, a simulated downstream user rebuilds the clean data
  exactly. With the flaws on, every problem found traces back to the ledger. Re-running from an
  earlier day gives identical files.

## Where to next

- **New here?** Start with the [Quick start](getting-started/quick-start.md).
- **Need to install something?** See [Setup](getting-started/setup.md).
- **Loading the files into a pipeline?** Read [Loading the data](guides/loading-the-data.md).
- **How does it work?** Read [How it works](concepts/how-it-works.md).
- **What mistakes were added on purpose?** See [Deliberate flaws](concepts/defects.md).
- **Which questions can the data answer?** See [Questions the data can answer](guides/business-questions.md).
- **How far can I trust the numbers?** See [How realistic is it?](concepts/calibration.md) and
  [What it is and is not](concepts/limitations.md).
- **Something failed?** See [Troubleshooting](guides/troubleshooting.md).
- **Unfamiliar word?** See the [Glossary](reference/glossary.md).
- **A table or column?** The data dictionaries are in the sidebar under **Reference**.
