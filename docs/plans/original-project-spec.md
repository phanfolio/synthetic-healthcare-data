# Original project specification (source of truth)

> Saved verbatim from the project owner's master prompt (sections 1–30, plus the
> design-rationale notes that followed it). The execution plan
> (`live-forward-engine-execution-plan.md`) cites this file as `SPEC §N`.
> Note: the repository renamed the two projects to archetype slugs:
> **Talkiatry → `behavioral_telehealth`**, **Mayo Clinic → `hospital_system`**.
> The generated organizations are fictional; never present generated data or
> assumptions as actual internal company information.

---

# Project: Synthetic Healthcare Data Generation Infrastructure

## 1. Role and overarching objective

Act as a senior Data Engineer, Healthcare Data Architect, and Simulation Engineer.

We are building two separate healthcare analytics engineering portfolio projects, specifically tailored to two job opportunities:

- **Talkiatry — Analytics Engineer**
- **Mayo Clinic — Data Analytics Solution Engineer**

Your responsibility is to design and implement the foundational data-generation infrastructure for both projects.

We need realistic, relationally consistent, longitudinal, multi-source synthetic healthcare datasets that simulate the data produced by real healthcare organizations and their operational systems.

These datasets will subsequently be ingested into separate cloud data platforms, transformed through dbt pipelines, modeled using dimensional modeling principles, and consumed by BI dashboards, predictive models, prescriptive analytics algorithms, and AI-enabled analytics applications.

The current scope is **upstream data sourcing, generation, simulation, and export** — not the downstream analytical applications themselves.

The organizations being simulated are fictional healthcare organizations inspired by the business models and operational challenges of Talkiatry and Mayo Clinic. Do not represent generated data or assumptions as actual internal company information.

---

## 2. Data generation philosophy

We do not want independently randomized rows in flat CSV files.

We want to simulate realistic healthcare business processes that produce interconnected data over time.

Use a hybrid approach consisting of:

1. Existing synthetic healthcare data generators.
2. Publicly available healthcare datasets and statistical distributions.
3. Custom programmatic data generators.
4. Probabilistic and conditional event generation.
5. Discrete-event simulation where resource constraints and event dependencies are important.

For example, a patient appointment should not be generated independently of patient intake, provider availability, insurance eligibility, and scheduling decisions.

Likewise, hospital bed occupancy should be derived from admissions, transfers, discharges, and staffed bed availability rather than independently randomized occupancy percentages.

Generate underlying transactional records, events, snapshots, and reference data from which downstream analytics can derive meaningful business metrics.

### Architectural principles

- Generate source-system data, not dimensional models.
- Preserve entity relationships and referential integrity.
- Model temporal dependencies and event lifecycles.
- Generate correlated variables and realistic conditional distributions.
- Support reproducibility through configurable random seeds.
- Externalize business assumptions into version-controlled configuration files.
- Support both historical bulk generation and incremental batch generation.
- Distinguish simulated ground truth from imperfect source-system representations.
- Keep the two organizations' populations, identifiers, operational logic, and outputs independent.
- Reuse common generation utilities where appropriate.
- Do not use real patient information or protected health information.

---

## 3. Shared data generation technology stack

Prioritize the following technologies:

| Technology | Responsibility                                   |
| ---------- | ------------------------------------------------ |
| Python     | Primary generation and simulation language       |
| Synthea    | Longitudinal synthetic clinical records          |
| Faker      | Synthetic identities and nonclinical attributes  |
| NumPy      | Numerical sampling and probability distributions |
| SciPy      | Statistical distributions and calibration        |
| Polars     | High-performance tabular processing              |
| PyArrow    | Arrow interoperability and Parquet exports       |
| SimPy      | Discrete-event simulation                        |
| Pydantic   | Configuration and schema validation              |
| YAML       | Simulation parameters and business assumptions   |
| DuckDB     | Local data inspection and validation             |
| pytest     | Automated generation and integrity tests         |
| Docker     | Reproducible runtime environment                 |
| Git        | Version control                                  |

Evaluate whether each technology is necessary for the initial implementation rather than introducing unnecessary dependencies.

Use Synthea as a clinical foundation where appropriate, but do not assume that Synthea provides all required operational datasets.

Custom generators will be necessary for scheduling, provider licensing, insurance networks, staffing, resource capacity, patient routing, bed management, and other organization-specific business processes.

Do not use the LLM itself to generate thousands of individual records. Implement deterministic and probabilistic programmatic generators that can scale.

---

## 4. External data sources and calibration

Research and evaluate the following sources.

### Synthetic clinical and administrative datasets

| Source                            | Intended use                                                                                                          |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Synthea                           | Synthetic patients, conditions, encounters, medications, procedures, observations and longitudinal clinical histories |
| SyntheticMass                     | Pre-generated synthetic patient populations                                                                           |
| CMS Medicare Claims SynPUF        | Claims structures and administrative data modeling references                                                         |
| CMS Synthetic Medicare Claims PUF | Enrollment, claims and prescription data schemas                                                                      |
| HL7 FHIR                          | Healthcare interoperability schemas and source-system representations                                                 |

### Population and healthcare market reference data

| Source                                   | Intended use                                                                                            |
| ---------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| US Census Bureau / ACS                   | Geographic and demographic distributions                                                                |
| HRSA                                     | Healthcare workforce availability and shortage areas                                                    |
| NPPES                                    | Provider taxonomy, specialty and geographic distributions                                               |
| SAMHSA                                   | Behavioral health demand and service utilization context                                                |
| CDC                                      | Population health and disease prevalence                                                                |
| CMS Provider Data                        | Hospital and healthcare facility characteristics                                                        |
| CMS Physician Fee Schedule               | Reference reimbursement amounts                                                                         |
| CMS public utilization datasets          | Service utilization and payment context                                                                 |
| AHRQ HCUP public statistics              | Hospital utilization and length-of-stay benchmarks                                                      |
| HHS historical hospital utilization data | Hospital capacity and utilization context                                                               |
| BLS                                      | Workforce composition and wage context                                                                  |
| MIMIC-IV                                 | Optional reference for clinical and hospital event structures, subject to access and usage restrictions |

Official starting points:

- https://github.com/synthetichealth/synthea
- https://synthea.mitre.org/
- https://data.cms.gov/
- https://data.cms.gov/provider-data/
- https://www.cms.gov/data-research/statistics-trends-and-reports/medicare-claims-synthetic-public-use-files
- https://data.hrsa.gov/
- https://npiregistry.cms.hhs.gov/
- https://www.samhsa.gov/data/
- https://data.census.gov/
- https://data.cdc.gov/
- https://healthdata.gov/
- https://hcup-us.ahrq.gov/
- https://www.bls.gov/
- https://physionet.org/content/mimiciv/

For each source, evaluate:

- Data availability and accessibility.
- Licensing and redistribution restrictions.
- Dataset format and schema.
- Population and geographic coverage.
- Temporal coverage.
- Relevant attributes and distributions.
- Whether the source provides actual synthetic records, reference data, or calibration statistics.
- Limitations and suitability for each project.

Do not assume that unrelated datasets can be joined at the individual-patient level. Maintain synthetic identity mappings explicitly.

Do not represent Medicare reimbursement rates as commercial insurance contract rates. Where private contract data are unavailable, generate explicitly hypothetical parameters.

Do not use synthetic claims datasets as reliable estimates of real-world prevalence or utilization without independent validation.

Maintain a source registry documenting provenance, retrieval dates, versions, licensing, and how each source informs the simulation.

---

# PROJECT A: TALKIATRY

## 5. Business context

Simulate a multi-state, telehealth-oriented outpatient psychiatry organization that connects patients with licensed psychiatric providers.

The organization must balance patient demand against provider capacity while accounting for:

- Patient clinical needs.
- Provider specialty and qualifications.
- State licensing restrictions.
- Insurance network participation.
- Insurance eligibility.
- Provider appointment availability.
- Patient scheduling preferences.
- Continuity of care.
- Provider workload.
- Financial sustainability.

The organization generates data across multiple operational systems, including patient intake, credentialing, scheduling, EHR, insurance verification, claims processing, and revenue cycle management.

### Downstream technology stack

The downstream Talkiatry analytics platform will prioritize:

- Snowflake
- dbt Core
- SQL
- Tableau
- Python
- dlt for ingestion
- Amazon S3 for landing storage
- Dagster as an optional orchestration layer
- GitHub Actions

The synthetic data generator should remain independent of these downstream technologies.

## 6. Business problem statements

The generated data must support analysis of the following questions:

1. Which states and markets have the largest mismatch between patient demand and provider capacity?
2. Where are patients experiencing friction throughout the intake-to-treatment funnel?
3. What factors contribute to appointment scheduling delays?
4. How do licensing and insurance network restrictions limit patient access?
5. Which providers are underutilized or overutilized?
6. What factors predict cancellations, no-shows, and patient attrition?
7. How does patient-provider matching affect appointment access and continuity of care?
8. Which insurance plans and services generate the highest claim denial rates?
9. What factors contribute to delayed or reduced reimbursement?
10. How can patients be algorithmically matched to appropriate providers while optimizing operational outcomes?

## 7. Required source-system datasets

The following represents a logical inventory of required datasets. Determine the appropriate physical tables, event streams, API payloads, and schemas during implementation.

### A. Patient and intake systems

Generate:

- Patients
- Patient demographics
- Geographic locations
- Contact preferences
- Referral sources
- Intake episodes
- Intake questionnaires
- Clinical needs
- Patient scheduling preferences
- Patient-provider preferences
- Insurance information
- Intake status history
- Intake abandonment events

Important attributes include patient ID, intake ID, referral date, state, preferred appointment times, presenting concerns, service needs, insurance plan, intake completion date, and disposition.

Include patients who never successfully schedule an appointment.

### B. Provider and credentialing systems

Generate:

- Providers
- Provider specialties
- Clinical qualifications
- State licenses
- License effective and expiration dates
- Credentialing status
- Provider insurance network participation
- Provider employment history
- Provider workload limits
- Provider service capabilities

Model many-to-many relationships between providers, states, specialties, services, and insurance plans.

Licensing and network participation must be temporally valid.

### C. Insurance and eligibility systems

Generate:

- Insurance payers
- Insurance plans
- Patient coverage periods
- Eligibility verification requests
- Eligibility verification responses
- Provider-network contracts
- Plan-specific coverage restrictions
- Authorization requirements
- Service reimbursement schedules
- Insurance changes

Distinguish between insurance coverage, provider network participation, insurance eligibility, and actual claim adjudication.

These are different business processes.

### D. Scheduling and capacity systems

Generate:

- Provider working schedules
- Appointment templates
- Appointment slots
- Available and blocked slots
- Provider time-off events
- Scheduling requests
- Appointments
- Appointment status history
- Rescheduling events
- Cancellations
- No-shows
- Waitlist entries
- Scheduling outreach events
- Historical scheduling or matching decisions

Availability must be represented at the appointment-slot level, not merely as a provider's aggregate weekly capacity.

Preserve historical availability and booking events so that past routing decisions can be reconstructed using information available at the time.

### E. Clinical and EHR systems

Generate or integrate:

- Patients
- Encounters
- Diagnoses
- Procedures and services
- Medications
- Clinical observations
- Psychiatric assessments
- Treatment plans
- Follow-up recommendations
- Longitudinal assessment results

Where appropriate, extend Synthea with synthetic behavioral-health records and assessment observations, such as PHQ-9 and GAD-7 scores.

Keep clinical models simplified and explicitly documented. Do not attempt to create clinically validated treatment recommendations.

### F. Claims and revenue cycle systems

Generate:

- Claims
- Claim lines
- Service codes
- Charges
- Claim submission events
- Claim adjudication events
- Remittance transactions
- Payments
- Denials
- Adjustment transactions
- Claim resubmissions
- Patient responsibility
- Write-offs
- Refunds

Model claims as longitudinal processes rather than static rows with randomly assigned payment statuses.

A claim may be submitted, denied, corrected, resubmitted, partially paid, adjusted, and eventually resolved.

### G. Marketing and referral systems — optional

Generate:

- Marketing channels
- Campaigns
- Referral partners
- Acquisition events
- Marketing spend
- Intake attribution

These datasets should support analysis of patient acquisition, conversion rates, and acquisition costs.

## 8. Talkiatry operational simulation

Model the following patient lifecycle:

Patient demand or referral
→ Intake initiated
→ Intake completed or abandoned
→ Insurance eligibility verified
→ Clinical needs assessed
→ Eligible provider candidates identified
→ Appointment availability evaluated
→ Appointment offered
→ Appointment accepted, declined, or waitlisted
→ Appointment scheduled
→ Appointment completed, cancelled, or missed
→ Encounter documented
→ Follow-up scheduled
→ Claim submitted
→ Claim adjudicated
→ Payment, denial, or adjustment

Generate realistic alternative paths rather than forcing every patient through successful treatment.

### Required simulation scenarios

Include configurable scenarios involving:

- Geographic demand and provider supply mismatches.
- Provider shortages.
- Insurance network incompatibilities.
- State-specific licensing restrictions.
- New provider onboarding.
- Provider departures.
- Insurance contract changes.
- Seasonal demand fluctuations.
- Appointment cancellations and no-shows.
- Waitlist accumulation.
- Appointment rescheduling.
- Claim denials and delayed reimbursements.
- Continuity-of-care requirements.

## 9. Data requirements for patient-provider routing

A major downstream component will be a prescriptive analytics and recommendation system that matches patients to providers.

The generated source data must support both eligibility filtering and quantitative scoring.

### Hard eligibility constraints

Provide data sufficient to determine:

- Whether the provider is licensed in the patient's applicable state.
- Whether the provider participates in the patient's insurance network.
- Whether patient coverage is active.
- Whether the requested service is within the provider's authorized scope.
- Whether an appropriate appointment slot is available.
- Whether the provider is accepting new patients.
- Whether relevant clinical or operational restrictions are satisfied.

### Soft optimization dimensions

Provide raw attributes from which downstream analytics can quantify:

- Appointment waiting time.
- Specialty and clinical-needs alignment.
- Scheduling preference alignment.
- Patient-provider preferences.
- Continuity of care.
- Provider utilization.
- Current and projected workload.
- Appointment acceptance probability.
- Historical attendance patterns.
- Financial and operational implications where appropriate.

Do not hardcode final feature scores or optimization weights.

Retain the underlying observations, timestamps, categorical values, and historical outcomes from which these scores can be derived.

The downstream candidate dataset may eventually have a grain of:

**One eligible patient-request and appointment-slot pair per evaluation timestamp.**

Do not generate this as a precomputed analytical table during the source-generation phase.

Preserve candidate eligibility and historical decision information where it would naturally exist in the simulated scheduling system.

Support evaluation against alternative routing policies by preserving:

- Historical decision timestamps.
- Policy versions.
- Candidate availability.
- Offered appointments.
- Patient acceptance and rejection events.
- Observed scheduling outcomes.
- Appointment completion outcomes.
- Simulation seeds and latent assumptions in separate ground-truth outputs.

Do not assume observed correlations automatically identify causal effects or optimal weighting policies.

## 10. Initial Talkiatry scale

Use the following configurable MVP defaults:

| Entity                | Initial scale                       |
| --------------------- | ----------------------------------- |
| States                | 5                                   |
| Patients              | 10,000                              |
| Psychiatric providers | 100                                 |
| Insurance payers      | 5–10                                |
| Insurance plans       | 15                                  |
| Simulation period     | 12 months                           |
| Appointment slots     | Derived from provider schedules     |
| Encounters            | Derived from completed appointments |
| Claims                | Derived from billable services      |

Support larger scale profiles without substantially changing the generation logic.

---

# PROJECT B: MAYO CLINIC

## 11. Business context

Simulate a multi-facility hospital system comprising inpatient departments, emergency departments, specialty services, and ambulatory care.

The organization needs to understand hospital operational performance, anticipate future resource demand, and optimize capacity allocation.

Operational data originate from EHR systems, admission-discharge-transfer systems, bed management systems, workforce management, scheduling, discharge coordination, and hospital finance systems.

### Downstream technology stack

The downstream Mayo Clinic analytics platform will prioritize:

- Databricks
- Delta Lake
- dbt Core
- SQL
- Unity Catalog
- Power BI
- Cube or dbt Semantic Layer
- Python
- scikit-learn and statsmodels
- Google OR-Tools
- FastAPI
- Next.js, React and TypeScript
- LLM-based conversational analytics
- Databricks Workflows

These are proposed portfolio technologies, not representations of Mayo Clinic's confirmed internal infrastructure.

The data generator should remain independent of the downstream implementation.

## 12. Business problem statements

The generated data must support analysis of the following questions:

1. Where are patients experiencing hospital throughput bottlenecks?
2. Which departments exhibit excessive bed utilization or capacity pressure?
3. What patient volumes should each department anticipate over the next 7–30 days?
4. Where is projected patient demand misaligned with staffing capacity?
5. What factors contribute to prolonged hospital stays?
6. Where are discharge planning and transfer workflows experiencing delays?
7. Which facilities have underutilized or overutilized resources?
8. Which departments experience elevated readmission rates?
9. How do operational inefficiencies affect hospital costs?
10. How can staffed beds and workforce resources be allocated against projected demand?
11. How can BI dashboards, conversational AI, and decision-support applications consume consistent governed metrics?

The primary focus should be patient throughput, capacity management, demand forecasting, and resource allocation.

## 13. Required source-system datasets

### A. Enterprise organizational systems

Generate:

- Healthcare facilities
- Hospitals
- Departments
- Service lines
- Hospital units
- Rooms
- Beds
- Cost centers
- Organizational hierarchies

Support different department types, such as:

- Emergency
- Intensive care
- General medicine
- Cardiology
- Neurology
- Orthopedics
- Surgery

Not every department must have the same operational workflow or type of capacity.

### B. Patient and clinical systems

Generate or integrate:

- Patients
- Demographics
- Encounters
- Diagnoses
- Procedures
- Clinical observations
- Medications
- Acuity classifications
- Encounter outcomes
- Clinical service requirements

Use Synthea as a starting point and supplement it with operational attributes and inpatient event histories.

Reconcile Synthea clinical histories with the simulated operational events rather than creating incompatible duplicate encounter histories.

### C. Admission, discharge and transfer systems (ADT)

Generate:

- Admission requests
- Emergency department arrivals
- Admission events
- Admission status changes
- Bed assignment requests
- Department transfers
- Unit transfers
- Discharge orders
- Discharge events
- Discharge dispositions
- Readmission events

Include both event occurrence timestamps and source-system recording timestamps.

Track the patient's journey through multiple departments and care settings.

The underlying ADT event history should allow reconstruction of patient census and occupancy at historical points in time.

### D. Bed management systems

Generate:

- Bed inventory
- Bed types
- Department-bed assignments
- Licensed bed capacity
- Staffed bed availability
- Bed status events
- Patient-bed assignments
- Bed occupancy intervals
- Bed cleaning requests
- Bed turnover events
- Maintenance-related closures
- Temporary capacity expansions
- Bed assignment queues

Distinguish among:

- Licensed beds.
- Physical beds.
- Staffed beds.
- Occupied beds.
- Temporarily unavailable beds.

Avoid treating all beds as interchangeable resources.

Capacity must reflect department compatibility, staffing availability, and operational restrictions.

Independent administrative snapshots may also be generated, but they should originate from the underlying state rather than unrelated random percentages.

### E. Workforce management systems

Generate:

- Employees
- Clinicians
- Staff roles
- Staff qualifications
- Department assignments
- Employment history
- Shift templates
- Planned shifts
- Actual shifts
- Attendance events
- Absences
- Overtime
- Temporary staffing
- Float-pool assignments
- Staffing requirements
- Staffing costs

Distinguish between planned staffing, actual staffing, required staffing, and available qualified staffing.

Support constraints involving department qualifications, shift durations, resource availability, and staffing budgets.

Any staffing ratios used in simulation must be documented as hypothetical or empirically sourced, rather than assumed clinical safety standards.

### F. Discharge coordination systems

Generate:

- Discharge planning episodes
- Medically-ready-for-discharge timestamps
- Discharge orders
- Discharge barriers
- Medication reconciliation completion
- Transportation availability
- Post-acute placement requests
- Care coordination events
- Discharge completion
- Discharge delays

Distinguish clinical readiness from operational readiness.

These data should support analysis of delays caused by coordination, placement, transportation, and other operational dependencies.

### G. Scheduling and ambulatory systems

Generate:

- Appointment requests
- Provider availability
- Scheduled appointments
- Cancellations
- No-shows
- Referral queues
- Specialty waitlists
- Elective procedure schedules

Where appropriate, elective scheduling should affect expected inpatient admissions and resource demand.

### H. Hospital finance systems

Generate:

- Department operating expenses
- Staffing expenses
- Overtime expenses
- Resource utilization costs
- Service charges
- Encounter-level cost records
- Budget allocations
- Temporary staffing expenses

Use explicitly documented hypothetical cost structures when reliable public benchmarks are unavailable.

## 14. Mayo Clinic operational simulation

Model the following patient lifecycle:

Patient arrival or scheduled admission
→ Triage and assessment
→ Admission decision
→ Bed request
→ Bed assignment or waiting queue
→ Department admission
→ Treatment and monitoring
→ Internal transfer where appropriate
→ Medically ready for discharge
→ Discharge coordination
→ Discharge completed
→ Bed cleaning and turnover
→ Bed becomes available

Use discrete-event simulation where it provides meaningful modeling of queues, constrained resources, service times, and patient flows.

### Required simulation scenarios

Include configurable scenarios involving:

- Seasonal admission surges.
- Weekday and weekend demand patterns.
- Emergency admission variability.
- Elective procedure scheduling.
- Department-specific length-of-stay distributions.
- Staffing absences.
- Temporary reductions in staffed capacity.
- Delayed discharges.
- Bed turnover delays.
- Internal transfer bottlenecks.
- Department capacity shortages.
- Facility-specific demand differences.
- Changes in staffing budgets.
- Resource shortages and subsequent recovery.

The simulation should permit these scenarios to interact.

For example:

Increased admission demand
→ Increased patient census
→ Reduced available bed capacity
→ Longer admission queues
→ Increased operational pressure

Any assumed relationship between staffing pressure and clinical or operational outcomes must be explicitly documented as a simulation assumption.

## 15. Data requirements for demand forecasting

The generated data must support time-series forecasting of:

- Patient arrivals.
- Admissions.
- Discharges.
- Inpatient census.
- Bed occupancy.
- Staffed bed demand.
- Department staffing requirements.
- Department-level capacity shortages.

Include relevant raw explanatory variables:

- Calendar dates.
- Day of week.
- Seasonality.
- Holidays.
- Scheduled procedures.
- Planned staffing.
- Known bed closures.
- Historical patient census.
- Historical admissions and discharges.
- Patient acuity mix.
- Length-of-stay distributions.

Distinguish information known at forecast time from information that becomes available afterward.

Prevent temporal leakage when producing historical datasets intended for model training and backtesting.

Do not generate fabricated final forecasts, model accuracy results, or predicted risks as source records.

These should be produced by downstream analytical models.

## 16. Data requirements for resource optimization

The downstream project will include mathematical optimization and what-if simulation.

Generate sufficient data to define:

- Department-level patient demand.
- Staffed and physical bed capacity.
- Available qualified staff.
- Shift coverage requirements.
- Staff compatibility across departments.
- Resource costs.
- Overtime restrictions.
- Budget constraints.
- Bed compatibility constraints.
- Existing resource allocations.
- Temporary resource expansion possibilities.
- Operational delay and overflow costs.

These datasets should allow the downstream system to evaluate questions such as:

- What happens if staffing is increased in one department?
- Can float-pool staff be reassigned to departments facing shortages?
- How does reducing discharge delays affect patient throughput?
- Which capacity adjustments minimize projected overflow and operational costs?
- What resource allocation is feasible under a fixed budget?

Do not precompute the optimal decisions.

Preserve the inputs, constraints, baseline allocations, and observed operational outcomes needed by downstream optimization engines.

## 17. Initial Mayo Clinic scale

Use the following configurable MVP defaults:

| Entity                   | Initial scale                   |
| ------------------------ | ------------------------------- |
| Hospital facilities      | 3                               |
| Departments              | 15–20 across all facilities     |
| Patients                 | 25,000                          |
| Physical beds            | 500 across all facilities       |
| Employees and clinicians | 1,500                           |
| Simulation period        | 24 months                       |
| ADT events               | Derived from patient flows      |
| Staffing records         | Derived from shift schedules    |
| Bed status records       | Derived from operational events |

Generate sufficient historical data before the analytical evaluation period to establish clinically and operationally plausible initial conditions.

Use configurable warm-up and end-of-simulation handling for patients admitted before or discharged after the main observation period.

---

# SHARED ENGINEERING REQUIREMENTS

## 18. Simulated source-system architecture

The projects should simulate data originating from heterogeneous operational systems, not a single clean database export.

Consider using:

| Source system           | Representation                           |
| ----------------------- | ---------------------------------------- |
| EHR                     | FHIR JSON/NDJSON and relational extracts |
| Scheduling system       | Relational CSV/Parquet extracts          |
| ADT system              | Timestamped event records                |
| Credentialing system    | Periodic relational snapshots            |
| Insurance verification  | JSON API-style responses                 |
| Claims processing       | Claims and transaction files             |
| Workforce management    | CSV/Parquet extracts                     |
| Bed management          | Event logs and periodic snapshots        |
| Finance system          | Periodic transaction extracts            |
| External reference data | Original public dataset formats          |

Start with straightforward local files. Actual mock APIs, relational databases, and streaming interfaces can be introduced later if they add meaningful data engineering complexity.

Do not create unnecessary services merely to imitate enterprise architecture.

## 19. State and event consistency

Implement a canonical internal simulation state that acts as the source of truth.

Business events should update that state, and source-system adapters should export relevant representations.

For example:

- Booking an appointment consumes an available appointment slot.
- Cancelling an appointment may release that slot.
- Completing an appointment creates an encounter.
- A billable encounter may create a claim.
- A claim payment follows the relevant claim submission and adjudication events.
- Admitting a patient into an inpatient bed changes its occupancy state.
- Discharging a patient initiates bed turnover.
- A bed cannot accept a new patient until its required turnover process is complete.
- Staffing absences may reduce the number of beds that can be operationally staffed.

Use state machines where necessary to enforce valid business-process transitions.

Explicitly distinguish between real simulated operational problems, such as legitimate claim denials and capacity shortages, and artificial source-system data defects.

## 20. Intentional data quality problems

Introduce controlled imperfections into exported source-system data after generating internally consistent ground truth.

Support configurable rates of:

- Duplicate records.
- Missing values.
- Inconsistent categorical representations.
- Inconsistent date formats.
- Delayed events.
- Out-of-order events.
- Late-arriving records.
- Source-system identifier mismatches.
- Retroactive corrections.
- Historical attribute changes.
- Schema drift.
- Partial batch failures.
- Replayed incremental batches.

Preserve clean ground truth and a separate defect manifest so downstream transformations can be objectively validated.

Ground truth and future simulation information must never leak into normal analytics inputs.

## 21. Historical and incremental generation

Support two execution modes.

### Historical bootstrap

Generate an initial historical dataset covering the configured simulation period.

### Incremental operation

Generate additional events, transactions, and updated records as simulated time advances.

Incremental generation must preserve existing entities and historical state.

It should support:

- New patients and providers.
- Newly scheduled appointments.
- Appointment cancellations and updates.
- Claims and payment updates.
- Admissions and discharges.
- Staffing changes.
- Capacity changes.
- Corrections to previously exported records.

Do not regenerate the entire dataset independently for every incremental run.

Persist simulation state and generation checkpoints so subsequent jobs remain consistent with prior batches.

Support idempotent exports or explicitly documented replay behavior.

## 22. Time modeling

Represent relevant timestamps independently:

- Scheduled event time.
- Actual event occurrence time.
- Source-system creation time.
- Source-system modification time.
- Effective start and end times.
- Export or extraction time.

Support UTC storage and appropriate local time zones.

Account for:

- Appointment scheduling time zones.
- Daylight saving time.
- Effective-dated licenses and contracts.
- Insurance coverage periods.
- Shift boundaries.
- Events spanning midnight.
- Historical corrections.
- Late-arriving data.

Preserve point-in-time reconstructability wherever applicable.

## 23. Configuration-driven generation

Externalize simulation parameters into YAML configuration files.

Configuration should control:

- Random seeds.
- Simulation dates.
- Population sizes.
- Geographic markets.
- Organization structure.
- Provider distributions.
- Staffing distributions.
- Insurance distributions.
- Appointment demand.
- Admission demand.
- Seasonal patterns.
- Length-of-stay distributions.
- Cancellation and no-show behavior.
- Claims processing delays.
- Reimbursement assumptions.
- Resource constraints.
- Scenario parameters.
- Data quality defect rates.
- Export formats.
- Batch frequencies.

Maintain an assumption registry distinguishing:

- Empirically sourced values.
- Derived statistical distributions.
- Simplified modeling assumptions.
- Hypothetical business policies.
- Deliberately injected stress scenarios.

Every important parameter should have documented units, meaning, provenance where available, and rationale.

Avoid scattering unexplained magic numbers throughout the codebase.

## 24. Repository organization

Use a modular repository structure conceptually resembling:

```
synthetic-healthcare-data/
├── common/
│   ├── config/
│   ├── schemas/
│   ├── generators/
│   ├── simulation/
│   ├── exporters/
│   ├── validation/
│   └── utilities/
│
├── reference_data/
│   ├── sources/
│   ├── downloads/
│   ├── calibration/
│   └── manifests/
│
├── talkiatry/
│   ├── config/
│   ├── schemas/
│   ├── generators/
│   ├── simulation/
│   ├── source_systems/
│   └── tests/
│
├── mayo/
│   ├── config/
│   ├── schemas/
│   ├── generators/
│   ├── simulation/
│   ├── source_systems/
│   └── tests/
│
├── outputs/
│   ├── talkiatry/
│   └── mayo/
│
├── scripts/
├── tests/
├── docs/
├── pyproject.toml
├── Dockerfile
└── README.md
```

This is a proposed organization, not a rigid requirement.

Each project must be independently runnable and configurable.

Do not commit unnecessarily large generated datasets or restricted reference data into Git.

## 25. Output requirements

Organize exported datasets by project, source system, entity, and extraction date where appropriate.

Prioritize:

- Parquet for scalable analytical ingestion.
- CSV for realistic periodic source extracts.
- JSON or NDJSON for hierarchical and event-oriented source records.
- Original Synthea FHIR exports where useful.

Maintain separate output locations for:

1. Raw synthetic source records.
2. External reference datasets.
3. Clean simulation ground truth.
4. Injected defect manifests.
5. Simulation checkpoints.
6. Validation reports.
7. Generation manifests.

Every generation run should produce metadata containing:

- Project identifier.
- Run identifier.
- Random seed.
- Configuration version or hash.
- Source dataset versions.
- Simulation period.
- Generation timestamp.
- Dataset names and schemas.
- Record counts.
- File checksums.
- Validation results.

## 26. Validation and testing

Implement automated checks for:

### Structural validity

- Expected schemas.
- Correct data types.
- Primary-key uniqueness.
- Required fields.
- Referential integrity.

### Temporal validity

- Valid event ordering.
- Nonoverlapping resource assignments.
- Valid effective-date ranges.
- No impossible event timestamps.

### Business-process validity

- Appointments do not double-book a provider unless deliberately represented as an error.
- Patient-provider licensing and network restrictions are respected by successful baseline bookings.
- Completed encounters correspond to appropriate appointment or admission events.
- Claims reference legitimate billable services.
- Financial transactions reconcile according to documented accounting rules.
- Hospital beds do not contain multiple patients simultaneously.
- Patients do not occupy multiple inpatient beds simultaneously.
- Staffing assignments respect modeled qualification and scheduling constraints.
- Discharge events release patient occupancy.
- Resource constraints generate waiting queues rather than impossible assignments.

### Statistical validity

- Reproducible distributions.
- Geographic variation.
- Temporal trends.
- Meaningful correlations.
- Appropriate scenario responses.
- Comparison against available public benchmarks.

Separate failures caused by generation bugs from deliberately injected source-system defects.

Generate validation summaries for both the clean simulation and imperfect exported datasets.

## 27. Documentation requirements

Produce:

- A project README.
- Data source registry.
- Business process documentation.
- Entity-relationship diagrams for the simulated operational systems.
- Source-system data dictionaries.
- Table grains and primary/foreign key documentation.
- Event lifecycle diagrams.
- Simulation assumption registry.
- Configuration documentation.
- Dataset generation instructions.
- Validation methodology.
- Example generated records.
- Known limitations and future improvements.

For every exported dataset, document:

- Source system.
- Business purpose.
- Record grain.
- Field names and types.
- Primary and foreign keys.
- Relationships.
- Nullability.
- Categorical domains.
- Timestamp semantics.
- Update behavior.
- Known imperfections.
- Downstream analytical use cases.

## 28. Implementation phases

### Phase 0 — Research and architecture

- Evaluate existing synthetic healthcare solutions.
- Evaluate public data availability.
- Determine which datasets can be sourced directly.
- Identify which datasets require custom generation.
- Define the organizational business processes.
- Design the source-system data models.
- Establish entity relationships and event lifecycles.
- Select an appropriate simulation approach.
- Identify assumptions, constraints, and implementation risks.

### Phase 1 — Shared generation foundation

- Implement reproducible configuration management.
- Integrate Synthea or pre-generated Synthea datasets.
- Implement shared entity generators.
- Implement reference-data loading.
- Implement schema validation.
- Implement export utilities.
- Implement generation manifests.
- Establish testing infrastructure.

### Phase 2 — Talkiatry MVP

Prioritize:

1. Patients and intake.
2. Providers and provider licensing.
3. Insurance plans and network participation.
4. Provider schedules and appointment slots.
5. Scheduling requests and appointment lifecycles.
6. Encounters and follow-up events.

Add claims and revenue cycle simulation after the core access and scheduling lifecycle is functioning.

### Phase 3 — Mayo Clinic MVP

Prioritize:

1. Facilities, departments, units and beds.
2. Patients and hospital encounters.
3. Staffing schedules and availability.
4. Admissions, discharges and transfers.
5. Bed assignments and resource utilization.
6. Discharge coordination and bed turnover.

Add advanced financial, ambulatory, and optimization-related inputs after the core hospital flow simulation is functioning.

### Phase 4 — Operational complexity

- Discrete-event resource simulation.
- Demand fluctuations.
- Temporally changing constraints.
- Incremental generation.
- Scenario configuration.
- Intentional data quality issues.
- Statistical calibration.
- Larger-scale generation.

### Phase 5 — Handoff

Produce validated, independently generated datasets for both downstream analytics platforms.

Confirm that the datasets support the specified business questions without requiring fabricated analytical results or independently randomized KPIs.

## 29. Explicit non-goals

Do not implement the following during the initial data-generation phase:

- Production Snowflake infrastructure.
- Production Databricks infrastructure.
- Bronze, silver, or gold dbt transformations.
- Star schemas or snowflake schemas.
- BI dashboards.
- Semantic layers.
- Patient-provider recommendation engines.
- Production forecasting models.
- Resource optimization algorithms.
- Conversational AI applications.
- Clinical decision-making systems.

These are downstream consumers of the generated datasets.

Design the source data to enable these applications, but maintain separation of responsibilities.

Simple SQL queries and exploratory summaries may be used for validation.

## 30. Initial assignment

(Superseded. Phases 0–1 were completed earlier and Phases 2–4 were partially implemented;
the execution plan defines the remaining work.)

---

# Design-rationale notes (from the project owner)

## Data generation vs. operational simulation

|                      | Data generation                      | Operational simulation              |
| -------------------- | ------------------------------------ | ----------------------------------- |
| Primary purpose      | Generate entities and attributes     | Simulate business processes         |
| Examples             | Patients, providers, insurance plans | Scheduling, admissions, discharges  |
| Time dependency      | Usually limited                      | Fundamental                         |
| Resource constraints | Usually static                       | Dynamic                             |
| Primary tools        | Faker, NumPy, Synthea                | SimPy, Python state machines        |
| Outputs              | Entity records                       | Events, transactions, state changes |

Generating 100 psychiatrists is straightforward. Simulating how their schedules fill up over
12 months — new patient demand, cancellations, licensing restrictions, follow-up appointments —
is where the most interesting analytical datasets come from.

## Synthea is a foundation, not the entire solution

Synthea supplies patients, clinical histories, encounters, diagnoses, medications, procedures and
observations. Custom generation supplies provider availability, scheduling queues, licensing
restrictions, insurance networks, staffing schedules, bed assignments and operational bottlenecks.
CMS synthetic claims files are useful for learning administrative data structure but are not
statistically representative clinical or financial data.

## Simulate ground truth, then simulate source systems

The canonical simulation state knows exactly what happened (e.g. P001 in B101 Jan 3 08:00–Jan 5
14:00). The exported ADT source data may contain a discharge recorded 2.5 hours late and a
duplicated admit event. Because ground truth is retained, downstream dbt transformations can be
verified to reconstruct the correct business reality.

## Summary of the two data stacks

| Component               | Talkiatry                       | Mayo Clinic                        |
| ----------------------- | ------------------------------- | ---------------------------------- |
| Healthcare domain       | Outpatient psychiatry           | Multi-facility hospital            |
| Primary simulation      | Patient-provider scheduling     | Patient flow and resource capacity |
| Central entity          | Patient intake episode          | Hospital encounter                 |
| Constrained resource    | Provider appointment slots      | Staffed beds and qualified staff   |
| Major event system      | Scheduling lifecycle            | ADT lifecycle                      |
| Financial domain        | Claims and reimbursement        | Operational costs and utilization  |
| Synthetic clinical data | Synthea + psychiatry extensions | Synthea + inpatient extensions     |
| Ingestion               | dlt / S3                        | Databricks ingestion               |
| Warehouse               | Snowflake                       | Databricks / Delta Lake            |
| Prescriptive analytics  | Patient-provider matching       | Resource allocation                |
| Predictive analytics    | Access, attendance, demand      | Admissions, census, capacity       |

## Recommended implementation priority

| Priority | Talkiatry                                 | Mayo Clinic                             |
| -------- | ----------------------------------------- | --------------------------------------- |
| P0       | Patients, providers, insurance, licensing | Patients, facilities, departments, beds |
| P1       | Intake, appointments, availability        | ADT events, staffing, bed assignments   |
| P2       | Encounters, follow-up appointments        | Discharge coordination, bed turnover    |
| P3       | Claims, payments, denials                 | Financial costs, ambulatory scheduling  |
| P4       | Advanced routing scenarios                | Advanced capacity scenarios             |

**We're building two synthetic healthcare organizations that produce data, rather than simply
building two synthetic datasets.**
