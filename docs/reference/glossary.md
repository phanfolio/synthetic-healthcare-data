# Glossary

Plain-English meanings for the words you will meet in these docs. The first table
covers healthcare terms, and the second covers data-engineering terms.

## Healthcare terms

| Term | Meaning |
|---|---|
| **ADT** | Admit, Discharge, Transfer. The record of where each patient is in the hospital: when they are registered, given a bed, moved, and sent home. |
| **ED** | Emergency Department, what most people call the ER. |
| **ESI** | Emergency Severity Index. A 1 to 5 score nurses give each ED patient to decide who is seen first (1 is the sickest). |
| **LWBS** | Left Without Being Seen. A patient who gives up waiting in the ED and leaves. |
| **Boarding** | An admitted patient stuck in the ED because no inpatient bed is ready. They take up an ED space while they wait. |
| **Inpatient / outpatient** | Inpatients stay overnight in a hospital bed. Outpatients visit and go home the same day. |
| **LOS / ALOS** | Length of Stay, and Average Length of Stay. How many days a patient spends in a bed. |
| **Census / occupancy** | Census is the number of patients in beds right now. Occupancy is that number divided by the number of beds. |
| **Medically ready** | The doctor says the patient is well enough to leave, even if they have not left yet. |
| **Discharge barrier** | Something that delays leaving after a patient is medically ready, such as waiting for a nursing-home bed or transport. |
| **Readmission** | A patient returns to the hospital soon after leaving, usually counted within 30 days. |
| **EVS** | Environmental Services, the cleaning crew. A bed cannot be reused until EVS has cleaned it. |
| **Turnover** | The time between one patient leaving a bed and the next one arriving. |
| **Elective admission** | A planned, non-emergency stay, such as scheduled surgery. |
| **Float pool / agency** | Nurses borrowed from other units (float pool) or hired from outside staffing companies (agency) when a shift is short. |
| **Callout** | An employee calling in sick or otherwise missing a shift. |
| **Provider** | A clinician who treats patients, such as a psychiatrist or therapist. |
| **State license** | Permission to treat patients in a given US state. A telehealth provider can only see patients in states where they hold a license. |
| **Payer / plan** | The insurance company (payer) and the specific insurance product (plan) that pays for care. |
| **In-network** | A provider who has a contract with a plan. Patients usually pay less to see them. |
| **No-show** | A patient who misses an appointment without cancelling. |
| **Intake** | The sign-up steps a new patient completes before they can book. People drop out along the way. |
| **Claim** | A bill sent to an insurance company. |
| **Adjudication** | The insurer's decision on a claim: pay it, pay part of it, or deny it. |
| **Denial** | The insurer refuses to pay a claim. |
| **Remit (remittance)** | A payment notice from the insurer, covering many claims at once. |
| **Write-off** | The practice gives up on collecting an unpaid amount. |

## Data terms

| Term | Meaning |
|---|---|
| **Source system** | A piece of software an organization runs day to day, such as a scheduling tool, a billing system, or the electronic health record. Each keeps its own tables. |
| **Ground truth** | The clean, correct version of what the simulation produced. |
| **Defect** | A flaw added on purpose to the delivered copy, such as a duplicate or a blank cell. |
| **Latent variable** | A hidden trait the simulation uses behind the scenes, such as how likely a patient is to miss appointments. It is kept with the ground truth and never delivered. |
| **Batch** | One day's worth of delivered files. |
| **Landing area (landing zone)** | The folder where a data team's tools pick up delivered files before processing them. |
| **Control record** | A small file written after all of a batch's data files. If it exists, the batch is complete. |
| **Manifest** | A record of what was produced, such as the defect ledger or the run summary. |
| **Seed** | A number that fixes the simulation's randomness. The same seed always gives the same data. |
| **Deterministic** | Gives the same result every time it is run the same way. |
| **Idempotent** | Safe to repeat. Running the same day twice leaves the data exactly as it was after the first run. |
| **Checkpoint** | A saved snapshot of the simulated world, taken at the end of a day. |
| **Event / entity / snapshot / reference table** | The four kinds of table in the delivered data. See [Reading the delivered files](landing-contract.md). |
| **Primary key / foreign key** | A primary key uniquely identifies a row. A foreign key is a column that points to a row in another table. |
| **Parquet** | A compact, fast column-based file format used for analytics. |
| **NDJSON** | A text file with one JSON record per line. |
| **dbt** | A popular tool for transforming data in a warehouse with SQL. |
| **DuckDB** | A small database that runs on your laptop and can query CSV and Parquet files directly. |
| **Schema drift** | A source system changes its table layout, for example by renaming a column. |
| **Calibration** | Adjusting the simulation's settings until its output matches real-world statistics. |
| **Time zone / UTC** | UTC is the world reference clock. This project stores every timestamp in UTC and converts to local time only for display. |
