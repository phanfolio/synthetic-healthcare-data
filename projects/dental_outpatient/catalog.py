"""Dental outpatient catalog (ADR-010: the catalog is the single source of truth).

M1 scope: organization and reference data — regions, locations, opening
hours, effective-dated region assignments, holidays, the synthetic procedure
taxonomy, payers and contracted fees, appointment status codes and monthly
location targets. Later milestones append scheduling, clinical and financial
entities.

Conventions specific to this project:

- Prefixes start with ``D`` (ADR-009).
- Money is stored as integer USD cents (``*_cents`` columns, Int64) so sums
  reconcile exactly; the other projects use Float64 dollars.
- Raw source codes (``financial_class``, ``status_code``) are delivered as the
  source system knows them; governed business categories are a downstream
  reference-table concern.
"""

from __future__ import annotations

from common.schemas.dataset import DatasetSpec, LoadClass, TsRole
from common.schemas.helpers import dataset_spec as _spec
from common.schemas.helpers import field_spec as _f

PROVIDER_ROLE_DOMAIN = ["dentist", "hygienist", "dental_assistant"]
PROCEDURE_CATEGORY_DOMAIN = [
    "diagnostic",
    "preventive",
    "restorative",
    "prosthodontic",
    "endodontic",
    "periodontic",
    "oral_surgery",
    "implant",
    "urgent",
]
FINANCIAL_CLASS_DOMAIN = ["PPO", "DHMO", "MCD", "CASH"]
#: Credential suffix by role (fictional providers; abbreviations only).
CREDENTIALS = {"dentist": ["DDS", "DMD"], "hygienist": ["RDH"], "dental_assistant": ["RDA"]}
CREDENTIAL_DOMAIN = sorted({c for values in CREDENTIALS.values() for c in values})
#: Practice-management appointment status codes ("broken" is dental
#: shorthand for a no-show).
APPOINTMENT_STATUS_CODES: list[tuple[str, str, bool]] = [
    ("SCH", "Scheduled", False),
    ("CNF", "Confirmed by patient", False),
    ("ARR", "Arrived / checked in", False),
    ("CMP", "Completed", True),
    ("BRK", "Broken appointment (no-show)", True),
    ("CXP", "Canceled by patient", True),
    ("CXO", "Canceled by office", True),
    ("RSC", "Rescheduled to a new appointment", True),
]
METRIC_CODE_DOMAIN = ["gross_production", "net_collections", "completed_visits", "new_patients"]
METRIC_UNITS = {
    "gross_production": "usd_cents",
    "net_collections": "usd_cents",
    "completed_visits": "count",
    "new_patients": "count",
}


TREATMENT_PLAN_STATUS_DOMAIN = ["open", "completed", "closed"]
TREATMENT_PLAN_ITEM_STATUS_DOMAIN = [
    "presented",
    "accepted",
    "declined",
    "scheduled",
    "completed",
]
CLAIM_STATUS_DOMAIN = ["submitted", "adjudicated", "denied", "paid", "closed"]
CLAIM_LINE_STATUS_DOMAIN = ["pending", "paid", "denied"]
DENIAL_REASON_DOMAIN = [
    "frequency_limit",
    "missing_documentation",
    "non_covered_benefit",
    "prior_authorization_required",
]
ADJUSTMENT_TYPE_DOMAIN = [
    "contractual",
    "denial_write_off",
    "small_balance_write_off",
    "courtesy",
]
PAYER_TYPE_DOMAIN = ["insurance", "patient"]
PAYMENT_METHOD_DOMAIN = ["eft", "check", "card", "cash"]
REFUND_REASON_DOMAIN = ["patient_overpayment"]

_REFERENCE_UPDATE = "Day 0 full image; re-delivered as a full image only when the set changes."

# ---------------------------------------------------------------------------
# org_system


REGION = _spec(
    "region",
    "org_system",
    LoadClass.reference,
    "One row per operational region.",
    "Management regions that locations roll up into.",
    _REFERENCE_UPDATE,
    "csv",
    _f("region_id", "Utf8", "Region identifier (DREG_ prefix).", pk=True),
    _f("name", "Utf8", "Region display name."),
    uses=["dim_facility region attributes", "regional scorecards"],
)

FACILITY = _spec(
    "facility",
    "org_system",
    LoadClass.entity,
    "One row per dental location (full image per change).",
    "Location master: size in operatories (dental chairs), opening date and status.",
    "Inserted when a location is announced (status 'planned'); updated when it opens.",
    "csv",
    _f("facility_id", "Utf8", "Stable location identifier (DFAC_ prefix).", pk=True),
    _f("name", "Utf8", "Location display name (fictional).", pii=True),
    _f(
        "facility_type",
        "Utf8",
        "Facility subtype; every location is a general-dentistry clinic.",
        domain=["dental_clinic"],
    ),
    _f("city", "Utf8", "Fictional neighborhood or city of the location."),
    _f("state", "Utf8", "US state the location operates in.", domain=["TX"]),
    _f("timezone", "Utf8", "IANA zone for location-local business days."),
    _f("operatory_count", "Int32", "Number of operatories (treatment chairs)."),
    _f(
        "opening_date",
        "Date",
        "Date the location opened, or is planned to open while status is 'planned'.",
    ),
    _f(
        "status",
        "Utf8",
        "Operating status as of the row's source_updated_at.",
        domain=["planned", "open", "closed"],
    ),
    uses=["dim_facility", "location ramp-up analysis", "production per chair"],
)

FACILITY_HOURS = _spec(
    "facility_hours",
    "org_system",
    LoadClass.entity,
    "One row per location x weekday it is open.",
    "Published weekly opening hours (local wall-clock times).",
    "Inserted with the location; updated when hours change.",
    "csv",
    _f("facility_hours_id", "Utf8", "Hours row identifier (DFHR_ prefix).", pk=True),
    _f("facility_id", "Utf8", "Location the hours belong to.", fk="facility.facility_id"),
    _f("weekday", "Int32", "Day of week, 0 = Monday .. 6 = Sunday."),
    _f("open_time", "Utf8", "Local opening time, HH:MM."),
    _f("close_time", "Utf8", "Local closing time, HH:MM."),
    unique_keys=[["facility_id", "weekday"]],
    uses=["open-hour capacity denominators", "weekend-hours analysis"],
)

FACILITY_REGION_ASSIGNMENT = _spec(
    "facility_region_assignment",
    "org_system",
    LoadClass.entity,
    "One row per location x region validity interval.",
    "Authoritative, effective-dated mapping of locations to regions.",
    (
        "Inserted when an assignment is created; a reassignment updates the old row's"
        " effective_to and inserts a new row, both published ahead of the effective date."
    ),
    "csv",
    _f(
        "facility_region_assignment_id",
        "Utf8",
        "Assignment identifier (DFRA_ prefix).",
        pk=True,
    ),
    _f("facility_id", "Utf8", "Assigned location.", fk="facility.facility_id"),
    _f("region_id", "Utf8", "Region the location reports into.", fk="region.region_id"),
    _f(
        "effective_from",
        "Date",
        "First day the assignment applies.",
        ts=TsRole.effective_start,
    ),
    _f(
        "effective_to",
        "Date",
        "Last day the assignment applies; null while current.",
        required=False,
        ts=TsRole.effective_end,
    ),
    unique_keys=[["facility_id", "effective_from"]],
    uses=["SCD Type 2 region attribute on dim_facility", "regional reorg restatements"],
)

HOLIDAY_CALENDAR = _spec(
    "holiday_calendar",
    "org_system",
    LoadClass.reference,
    "One row per observed closure date.",
    "Group-wide closure days (known in advance).",
    _REFERENCE_UPDATE,
    "csv",
    _f("holiday_calendar_id", "Utf8", "Holiday row identifier (DHOL_ prefix).", pk=True),
    _f("holiday_date", "Date", "Observed closure date."),
    _f("name", "Utf8", "Holiday name."),
    unique_keys=[["holiday_date"]],
    uses=["dim_date closure flag", "open-day denominators"],
)

# ---------------------------------------------------------------------------
# pms_system (practice management)


PROCEDURE = _spec(
    "procedure",
    "pms_system",
    LoadClass.reference,
    "One row per procedure code.",
    "Synthetic procedure taxonomy with standard chair time and list fee.",
    _REFERENCE_UPDATE,
    "csv",
    _f("procedure_id", "Utf8", "Procedure identifier (DPRC_ prefix).", pk=True),
    _f(
        "procedure_code",
        "Utf8",
        "Internal synthetic code (not a licensed dental code set).",
    ),
    _f("name", "Utf8", "Procedure description."),
    _f(
        "category",
        "Utf8",
        "Practice-management category of the procedure.",
        domain=PROCEDURE_CATEGORY_DOMAIN,
    ),
    _f("standard_minutes", "Int32", "Standard chair time in minutes."),
    _f("list_fee_cents", "Int64", "List (usual and customary) fee in USD cents."),
    unique_keys=[["procedure_code"]],
    uses=["dim_procedure", "procedure mix", "service-line mapping seeds"],
)

PROCEDURE_ROLE_ELIGIBILITY = _spec(
    "procedure_role_eligibility",
    "pms_system",
    LoadClass.reference,
    "One row per procedure x eligible performing role.",
    "Which provider roles may perform each procedure.",
    _REFERENCE_UPDATE,
    "csv",
    _f(
        "procedure_role_eligibility_id",
        "Utf8",
        "Eligibility row identifier (DPRE_ prefix).",
        pk=True,
    ),
    _f("procedure_id", "Utf8", "Procedure.", fk="procedure.procedure_id"),
    _f("provider_role", "Utf8", "Role allowed to perform it.", domain=PROVIDER_ROLE_DOMAIN),
    unique_keys=[["procedure_id", "provider_role"]],
    uses=["hygiene vs doctor production split", "provider/procedure compatibility tests"],
)

APPOINTMENT_STATUS = _spec(
    "appointment_status",
    "pms_system",
    LoadClass.reference,
    "One row per practice-management appointment status code.",
    "Source code list for appointment statuses (raw codes, not governed categories).",
    _REFERENCE_UPDATE,
    "csv",
    _f("appointment_status_id", "Utf8", "Status row identifier (DAST_ prefix).", pk=True),
    _f(
        "status_code",
        "Utf8",
        "Raw status code used by the scheduling screens.",
        domain=[code for code, _, _ in APPOINTMENT_STATUS_CODES],
    ),
    _f("description", "Utf8", "Source-system description of the code."),
    _f("is_terminal", "Boolean", "Whether an appointment can leave this status."),
    unique_keys=[["status_code"]],
    uses=["ref_appointment_status seed mapping", "no-show and cancellation definitions"],
)

# ---------------------------------------------------------------------------
# billing_system


PAYER = _spec(
    "payer",
    "billing_system",
    LoadClass.reference,
    "One row per payer (including the self-pay pseudo-payer).",
    "Payers the group bills, with the billing system's raw financial class.",
    _REFERENCE_UPDATE,
    "csv",
    _f("payer_id", "Utf8", "Payer identifier (DPAY_ prefix).", pk=True),
    _f("name", "Utf8", "Payer name (fictional)."),
    _f(
        "financial_class",
        "Utf8",
        "Raw billing financial class code.",
        domain=FINANCIAL_CLASS_DOMAIN,
    ),
    uses=["ref_payer_category seed mapping", "payer mix", "write-offs by payer"],
)

FEE_SCHEDULE = _spec(
    "fee_schedule",
    "billing_system",
    LoadClass.reference,
    "One row per payer x procedure x effective period.",
    "Contracted allowed amounts and coverage by payer.",
    _REFERENCE_UPDATE,
    "csv",
    _f("fee_schedule_id", "Utf8", "Fee row identifier (DFEE_ prefix).", pk=True),
    _f("payer_id", "Utf8", "Payer.", fk="payer.payer_id"),
    _f("procedure_id", "Utf8", "Procedure.", fk="procedure.procedure_id"),
    _f("is_covered", "Boolean", "Whether the payer covers the procedure at all."),
    _f(
        "allowed_amount_cents",
        "Int64",
        "Contracted allowed amount in USD cents (the list fee for self-pay).",
    ),
    _f(
        "effective_from",
        "Date",
        "First day the fee applies.",
        ts=TsRole.effective_start,
    ),
    _f(
        "effective_to",
        "Date",
        "Last day the fee applies; null while current.",
        required=False,
        ts=TsRole.effective_end,
    ),
    unique_keys=[["payer_id", "procedure_id", "effective_from"]],
    uses=["contractual adjustment checks", "expected collections"],
)

# ---------------------------------------------------------------------------
# finance_system


LOCATION_TARGET = _spec(
    "location_target",
    "finance_system",
    LoadClass.entity,
    "One row per location x metric x month.",
    "Approved monthly budget targets per location (authoritative target source).",
    (
        "Inserted when a calendar year's budget is published, or when a newly"
        " announced location is added to the current year's budget."
    ),
    "csv",
    _f("location_target_id", "Utf8", "Target row identifier (DTGT_ prefix).", pk=True),
    _f("facility_id", "Utf8", "Budgeted location.", fk="facility.facility_id"),
    _f("metric_code", "Utf8", "Budgeted KPI.", domain=METRIC_CODE_DOMAIN),
    _f("period_start", "Date", "First day of the budget month."),
    _f("target_value", "Int64", "Target for the month, in `unit`."),
    _f("unit", "Utf8", "Unit of target_value.", domain=sorted(set(METRIC_UNITS.values()))),
    _f("budget_version", "Utf8", "Budget the row belongs to, e.g. FY2026-v1."),
    unique_keys=[["facility_id", "metric_code", "period_start"]],
    uses=["fact_location_target", "target attainment", "executive scorecard"],
)

# ---------------------------------------------------------------------------
# workforce (pms_system provider master + scheduling, hr_system time off)


PROVIDER = _spec(
    "provider",
    "pms_system",
    LoadClass.entity,
    "One row per provider (full image per change).",
    "Dentists, hygienists and dental assistants with role, employment type and tenure.",
    (
        "Inserted when a hire is entered (status 'hired', ahead of the start date);"
        " updated when they start, give notice (termination_date set) and leave."
    ),
    "csv",
    _f("provider_id", "Utf8", "Provider identifier (DPRV_ prefix).", pk=True),
    _f("first_name", "Utf8", "Synthetic first name.", pii=True),
    _f("last_name", "Utf8", "Synthetic last name.", pii=True),
    _f("provider_role", "Utf8", "Clinical role.", domain=PROVIDER_ROLE_DOMAIN),
    _f("credential", "Utf8", "Credential suffix.", domain=CREDENTIAL_DOMAIN),
    _f(
        "employment_type",
        "Utf8",
        "Full or part time.",
        domain=["full_time", "part_time"],
    ),
    _f("hire_date", "Date", "First working day."),
    _f(
        "termination_date",
        "Date",
        "Last working day; null while no departure is recorded.",
        required=False,
    ),
    _f(
        "status",
        "Utf8",
        "Employment status as of source_updated_at.",
        domain=["hired", "active", "terminated"],
    ),
    uses=["dim_provider", "provider productivity", "vacancy and turnover analysis"],
)

PROVIDER_FACILITY_ASSIGNMENT = _spec(
    "provider_facility_assignment",
    "pms_system",
    LoadClass.entity,
    "One row per provider x location validity interval.",
    "Which locations a provider works at; floating dentists have two.",
    "Inserted with the hire; effective_to set when the provider leaves.",
    "csv",
    _f(
        "provider_facility_assignment_id",
        "Utf8",
        "Assignment identifier (DPFA_ prefix).",
        pk=True,
    ),
    _f("provider_id", "Utf8", "Assigned provider.", fk="provider.provider_id"),
    _f("facility_id", "Utf8", "Location worked at.", fk="facility.facility_id"),
    _f("is_primary", "Boolean", "Whether this is the provider's home location."),
    _f("effective_from", "Date", "First day of the assignment.", ts=TsRole.effective_start),
    _f(
        "effective_to",
        "Date",
        "Last day of the assignment; null while current.",
        required=False,
        ts=TsRole.effective_end,
    ),
    unique_keys=[["provider_id", "facility_id", "effective_from"]],
    uses=["bridge_provider_facility", "multi-location staffing"],
)

SCHEDULE_TEMPLATE = _spec(
    "schedule_template",
    "pms_system",
    LoadClass.entity,
    "One row per provider x weekday x location validity interval.",
    "A provider's recurring weekly working pattern (local wall-clock times).",
    "Inserted with the hire; effective_to set when the provider leaves.",
    "csv",
    _f("schedule_template_id", "Utf8", "Template row identifier (DSTM_ prefix).", pk=True),
    _f("provider_id", "Utf8", "Provider.", fk="provider.provider_id"),
    _f("facility_id", "Utf8", "Location worked that weekday.", fk="facility.facility_id"),
    _f("weekday", "Int32", "Day of week, 0 = Monday .. 6 = Sunday."),
    _f("start_time", "Utf8", "Local shift start, HH:MM."),
    _f("end_time", "Utf8", "Local shift end, HH:MM."),
    _f(
        "break_start_time",
        "Utf8",
        "Local start of the unbookable break, HH:MM; null for short shifts.",
        required=False,
    ),
    _f("break_minutes", "Int32", "Break length in minutes (0 for short shifts)."),
    _f("effective_from", "Date", "First day the pattern applies.", ts=TsRole.effective_start),
    _f(
        "effective_to",
        "Date",
        "Last day the pattern applies; null while current.",
        required=False,
        ts=TsRole.effective_end,
    ),
    unique_keys=[["provider_id", "weekday", "effective_from"]],
    uses=["planned capacity", "coverage by weekday"],
)

PROVIDER_AVAILABILITY = _spec(
    "provider_availability",
    "pms_system",
    LoadClass.entity,
    "One row per provider x location x time interval on a work date.",
    (
        "Published bookable (clinical) and unbookable (break) time for dentists and"
        " hygienists; the denominator for fill rate and utilization."
    ),
    (
        "Inserted on a rolling horizon each morning; updated to status 'cancelled'"
        " when time off, a sick call or a departure removes it."
    ),
    "csv",
    _f(
        "provider_availability_id",
        "Utf8",
        "Availability interval identifier (DPAV_ prefix).",
        pk=True,
    ),
    _f("provider_id", "Utf8", "Provider.", fk="provider.provider_id"),
    _f("facility_id", "Utf8", "Location of the interval.", fk="facility.facility_id"),
    _f("work_date", "Date", "Local work date of the interval."),
    _f("start_at", "DatetimeUTC", "Interval start.", ts=TsRole.scheduled),
    _f("end_at", "DatetimeUTC", "Interval end.", ts=TsRole.scheduled),
    _f(
        "availability_type",
        "Utf8",
        "Kind of time.",
        domain=["clinical", "break"],
    ),
    _f("is_bookable", "Boolean", "Whether appointments may be booked in the interval."),
    _f("status", "Utf8", "Interval status.", domain=["published", "cancelled"]),
    _f(
        "cancel_reason",
        "Utf8",
        "Why a published interval was cancelled; null while published.",
        required=False,
        domain=["vacation", "training", "sick", "separation"],
    ),
    unique_keys=[["provider_id", "start_at"]],
    uses=["bookable minutes", "fill rate", "provider utilization", "unused capacity"],
)

TIME_OFF = _spec(
    "time_off",
    "hr_system",
    LoadClass.event,
    "One row per time-off request or sick call.",
    "Planned (vacation, training) and unplanned (sick) provider absences.",
    "Append-only; rows whose recorded_at falls in the batch window.",
    "ndjson",
    _f("time_off_id", "Utf8", "Time-off identifier (DTOF_ prefix).", pk=True),
    _f("provider_id", "Utf8", "Absent provider.", fk="provider.provider_id"),
    _f("kind", "Utf8", "Absence type.", domain=["vacation", "training", "sick"]),
    _f("start_date", "Date", "First day off."),
    _f("end_date", "Date", "Last day off."),
    _f("is_planned", "Boolean", "False for same-day sick calls."),
    uses=["absence analysis", "capacity loss attribution"],
)

# ---------------------------------------------------------------------------
# patients and scheduling (pms_system)

APPOINTMENT_TYPE_DOMAIN = ["new_patient", "hygiene_recall", "urgent", "restorative"]
STATUS_CODE_DOMAIN = [code for code, _, _ in APPOINTMENT_STATUS_CODES]

PATIENT = _spec(
    "patient",
    "pms_system",
    LoadClass.entity,
    "One row per registered patient (full image per change).",
    "Synthetic patients with home location and primary payer.",
    "Inserted at registration (day 0 for the existing panel, else at first request).",
    "csv",
    _f("patient_id", "Utf8", "Patient identifier (DPAT_ prefix).", pk=True),
    _f("first_name", "Utf8", "Synthetic first name.", pii=True),
    _f("last_name", "Utf8", "Synthetic last name.", pii=True),
    _f("sex", "Utf8", "Recorded sex.", domain=["F", "M"]),
    _f("birth_date", "Date", "Synthetic date of birth.", pii=True),
    _f(
        "home_facility_id",
        "Utf8",
        "Location the patient usually visits.",
        fk="facility.facility_id",
    ),
    _f(
        "payer_id",
        "Utf8",
        "Primary payer (self-pay pseudo-payer if uninsured).",
        fk="payer.payer_id",
    ),
    uses=["dim_patient", "new vs returning patients", "payer mix"],
)

APPOINTMENT_REQUEST = _spec(
    "appointment_request",
    "pms_system",
    LoadClass.event,
    "One row per request for an appointment (booked or not).",
    (
        "Demand as it reached the office, including requests that found no acceptable"
        " slot, so unmet demand is measurable."
    ),
    "Append-only; rows whose recorded_at falls in the batch window.",
    "ndjson",
    _f("appointment_request_id", "Utf8", "Request identifier (DARQ_ prefix).", pk=True),
    _f("patient_id", "Utf8", "Requesting patient.", fk="patient.patient_id"),
    _f("facility_id", "Utf8", "Requested location.", fk="facility.facility_id"),
    _f("appointment_type", "Utf8", "Requested visit type.", domain=APPOINTMENT_TYPE_DOMAIN),
    _f(
        "channel",
        "Utf8",
        "How the request arrived.",
        domain=["phone", "web", "walk_in", "recall_outreach", "treatment_plan"],
    ),
    _f("is_new_patient", "Boolean", "Whether the patient registered with this request."),
    _f("earliest_date", "Date", "Earliest date the office could offer."),
    _f(
        "first_available_date",
        "Date",
        "Earliest date with an open slot within the published horizon; null if none.",
        required=False,
    ),
    _f(
        "disposition",
        "Utf8",
        "Outcome of the request.",
        domain=["booked", "no_acceptable_slot"],
    ),
    _f(
        "appointment_id",
        "Utf8",
        "Appointment booked for the request; null when not booked.",
        required=False,
        fk="appointment.appointment_id",
    ),
    _f(
        "treatment_plan_id",
        "Utf8",
        "Treatment plan this restorative request books for; null for non-plan requests.",
        required=False,
        fk="treatment_plan.treatment_plan_id",
    ),
    uses=["appointment demand", "unmet demand", "days to first available"],
)

APPOINTMENT = _spec(
    "appointment",
    "pms_system",
    LoadClass.entity,
    "One row per scheduled appointment (full image per status change).",
    "Scheduled visits with provider, time and the practice-management status code.",
    (
        "Inserted when booked (status SCH); updated on confirmation, cancellation,"
        " rescheduling, check-in, completion or no-show."
    ),
    "csv",
    _f("appointment_id", "Utf8", "Appointment identifier (DAPT_ prefix).", pk=True),
    _f(
        "appointment_request_id",
        "Utf8",
        "Originating request; rebooked appointments keep the original request.",
        fk="appointment_request.appointment_request_id",
    ),
    _f("patient_id", "Utf8", "Patient.", fk="patient.patient_id"),
    _f("facility_id", "Utf8", "Location.", fk="facility.facility_id"),
    _f("provider_id", "Utf8", "Booked provider.", fk="provider.provider_id"),
    _f("appointment_type", "Utf8", "Visit type.", domain=APPOINTMENT_TYPE_DOMAIN),
    _f("scheduled_start_at", "DatetimeUTC", "Scheduled start.", ts=TsRole.scheduled),
    _f("scheduled_end_at", "DatetimeUTC", "Scheduled end.", ts=TsRole.scheduled),
    _f(
        "status_code", "Utf8", "Current status (see appointment_status).", domain=STATUS_CODE_DOMAIN
    ),
    _f(
        "cancel_reason",
        "Utf8",
        "Why it was cancelled or rescheduled; null otherwise.",
        required=False,
        domain=["patient_request", "provider_unavailable"],
    ),
    _f(
        "rescheduled_to_appointment_id",
        "Utf8",
        "Replacement appointment when status is RSC.",
        required=False,
        fk="appointment.appointment_id",
    ),
    _f(
        "recall_id",
        "Utf8",
        "Recall this visit satisfies, for hygiene recalls.",
        required=False,
        fk="recall.recall_id",
    ),
    uses=["fact_appointment", "no-show and cancellation rates", "fill rate numerator"],
)

APPOINTMENT_EVENT = _spec(
    "appointment_event",
    "pms_system",
    LoadClass.event,
    "One row per appointment status change.",
    "Full status history of every appointment, in order.",
    "Append-only; rows whose recorded_at falls in the batch window.",
    "ndjson",
    _f("appointment_event_id", "Utf8", "Event identifier (DAEV_ prefix).", pk=True),
    _f("appointment_id", "Utf8", "Appointment.", fk="appointment.appointment_id"),
    _f("status_code", "Utf8", "Status entered.", domain=STATUS_CODE_DOMAIN),
    _f(
        "reason",
        "Utf8",
        "Reason for cancellations and reschedules; null otherwise.",
        required=False,
        domain=["patient_request", "provider_unavailable"],
    ),
    uses=["status history", "time-to-cancel analysis"],
)

RECALL = _spec(
    "recall",
    "pms_system",
    LoadClass.entity,
    "One row per recall (recommended return visit).",
    "Six-month hygiene recalls and whether they were scheduled, completed or lapsed.",
    "Inserted when a qualifying visit completes (day 0 for the panel); updated as it progresses.",
    "csv",
    _f("recall_id", "Utf8", "Recall identifier (DRCL_ prefix).", pk=True),
    _f("patient_id", "Utf8", "Patient due.", fk="patient.patient_id"),
    _f(
        "origin_appointment_id",
        "Utf8",
        "Completed visit that created the recall; null for the day-0 panel.",
        required=False,
        fk="appointment.appointment_id",
    ),
    _f("due_date", "Date", "Date the patient is due back."),
    _f(
        "status",
        "Utf8",
        "Recall status as of source_updated_at.",
        domain=["pending", "scheduled", "completed", "lapsed"],
    ),
    _f(
        "scheduled_appointment_id",
        "Utf8",
        "Appointment booked for the recall.",
        required=False,
        fk="appointment.appointment_id",
    ),
    uses=["recall compliance", "patient retention", "follow-up completion"],
)

# ---------------------------------------------------------------------------
# clinical (pms_system)


ENCOUNTER = _spec(
    "encounter",
    "pms_system",
    LoadClass.event,
    "One row per completed patient visit.",
    (
        "Actual clinical visit written at check-out, linking the appointment,"
        " patient, facility and booked provider."
    ),
    "Append-only; rows whose recorded_at falls in the batch window.",
    "ndjson",
    _f("encounter_id", "Utf8", "Encounter identifier (DENC_ prefix).", pk=True),
    _f(
        "appointment_id",
        "Utf8",
        "Completed appointment that produced the encounter.",
        fk="appointment.appointment_id",
    ),
    _f("patient_id", "Utf8", "Patient seen.", fk="patient.patient_id"),
    _f("facility_id", "Utf8", "Location of the visit.", fk="facility.facility_id"),
    _f(
        "provider_id",
        "Utf8",
        "Booked provider on the appointment.",
        fk="provider.provider_id",
    ),
    _f(
        "checked_in_at",
        "DatetimeUTC",
        "When the patient arrived and checked in.",
        ts=TsRole.occurred,
    ),
    _f(
        "checked_out_at",
        "DatetimeUTC",
        "When the visit completed at chairside.",
        ts=TsRole.occurred,
    ),
    unique_keys=[["appointment_id"]],
    uses=["fact_encounter", "completed visits", "chair time utilization"],
)

PROCEDURE_PERFORMED = _spec(
    "procedure_performed",
    "pms_system",
    LoadClass.event,
    "One row per performed procedure line (also the patient-ledger charge line).",
    (
        "Completed procedures posted to the patient ledger at check-out with list-price"
        " gross charge and rendering provider (hygiene exams attribute to a dentist)."
    ),
    "Append-only; rows whose recorded_at falls in the batch window.",
    "ndjson",
    _f(
        "procedure_performed_id",
        "Utf8",
        "Performed procedure / ledger charge identifier (DPRF_ prefix).",
        pk=True,
    ),
    _f(
        "encounter_id",
        "Utf8",
        "Visit in which the procedure was performed.",
        fk="encounter.encounter_id",
    ),
    _f("procedure_id", "Utf8", "Procedure performed.", fk="procedure.procedure_id"),
    _f(
        "rendering_provider_id",
        "Utf8",
        "Provider credited with performing the procedure (must match procedure_role_eligibility).",
        fk="provider.provider_id",
    ),
    _f(
        "tooth_or_area",
        "Utf8",
        "Synthetic tooth number or oral area; null for whole-mouth services.",
        required=False,
    ),
    _f("quantity", "Int32", "Units performed (>= 1)."),
    _f(
        "gross_charge_cents",
        "Int64",
        "Posted charge in USD cents (list fee x quantity on the service date).",
    ),
    _f(
        "treatment_plan_item_id",
        "Utf8",
        "Treatment-plan item fulfilled by this procedure; null for routine/unplanned services.",
        required=False,
        fk="treatment_plan_item.treatment_plan_item_id",
    ),
    _f("service_date", "Date", "Local date of service."),
    uses=[
        "fact_billing",
        "gross production",
        "hygiene vs doctor production",
        "patient ledger open balance",
    ],
)

TREATMENT_PLAN = _spec(
    "treatment_plan",
    "pms_system",
    LoadClass.entity,
    "One row per diagnosed treatment plan (full image per status change).",
    (
        "Treatment plans created when an exam diagnoses restorative, periodontal,"
        " endodontic, surgical or prosthodontic need."
    ),
    (
        "Inserted when presented at the diagnosing exam; updated when all accepted"
        " items complete or the plan closes."
    ),
    "csv",
    _f("treatment_plan_id", "Utf8", "Treatment plan identifier (DTPL_ prefix).", pk=True),
    _f("patient_id", "Utf8", "Patient the plan is for.", fk="patient.patient_id"),
    _f("facility_id", "Utf8", "Location where the plan was presented.", fk="facility.facility_id"),
    _f(
        "diagnosing_provider_id",
        "Utf8",
        "Dentist who diagnosed the plan.",
        fk="provider.provider_id",
    ),
    _f(
        "encounter_id",
        "Utf8",
        "Encounter in which the findings were diagnosed.",
        fk="encounter.encounter_id",
    ),
    _f(
        "presented_at",
        "DatetimeUTC",
        "When the plan was presented to the patient.",
        ts=TsRole.occurred,
    ),
    _f(
        "status",
        "Utf8",
        "Plan lifecycle status as of source_updated_at.",
        domain=TREATMENT_PLAN_STATUS_DOMAIN,
    ),
    uses=["case acceptance", "treatment plan conversion"],
)

TREATMENT_PLAN_ITEM = _spec(
    "treatment_plan_item",
    "pms_system",
    LoadClass.entity,
    "One row per recommended procedure line on a treatment plan (full image per status change).",
    (
        "Individual diagnosed procedures tracking presentation, patient decision,"
        " scheduling and completion."
    ),
    (
        "Inserted at presentation; updated on acceptance/decline, booking,"
        " cancellation re-queue and completion."
    ),
    "csv",
    _f(
        "treatment_plan_item_id",
        "Utf8",
        "Treatment plan item identifier (DTPI_ prefix).",
        pk=True,
    ),
    _f(
        "treatment_plan_id",
        "Utf8",
        "Owning treatment plan.",
        fk="treatment_plan.treatment_plan_id",
    ),
    _f("procedure_id", "Utf8", "Recommended procedure.", fk="procedure.procedure_id"),
    _f(
        "tooth_or_area",
        "Utf8",
        "Synthetic tooth number or quadrant/arch.",
        required=False,
    ),
    _f("quantity", "Int32", "Recommended units (>= 1)."),
    _f(
        "estimated_fee_cents",
        "Int64",
        "Estimated gross fee in USD cents (list fee x quantity at presentation).",
    ),
    _f(
        "estimated_patient_cents",
        "Int64",
        "Estimated patient out-of-pocket share in USD cents under the patient's primary payer.",
    ),
    _f(
        "status",
        "Utf8",
        "Item status as of source_updated_at.",
        domain=TREATMENT_PLAN_ITEM_STATUS_DOMAIN,
    ),
    _f(
        "decided_at",
        "DatetimeUTC",
        "When the patient accepted or declined the item; null while presented.",
        required=False,
        ts=TsRole.occurred,
    ),
    _f(
        "scheduled_appointment_id",
        "Utf8",
        "Restorative appointment currently booked for the item; null when unscheduled.",
        required=False,
        fk="appointment.appointment_id",
    ),
    _f(
        "completed_procedure_performed_id",
        "Utf8",
        "Performed procedure that completed the item; null until completed.",
        required=False,
        fk="procedure_performed.procedure_performed_id",
    ),
    uses=["case acceptance rate", "unscheduled treatment backlog ($)"],
)

# ---------------------------------------------------------------------------
# revenue_system (claims, adjustments, payments, allocations, refunds)


CLAIM = _spec(
    "claim",
    "revenue_system",
    LoadClass.entity,
    "One row per insurance claim (full image per status change).",
    (
        "Thin insurance claim header for covered procedures on insured encounters"
        " (excludes self-pay and non-covered lines)."
    ),
    "Inserted when submitted; updated at adjudication, payment and closure.",
    "csv",
    _f("claim_id", "Utf8", "Claim identifier (DCLM_ prefix).", pk=True),
    _f("encounter_id", "Utf8", "Encounter billed.", fk="encounter.encounter_id"),
    _f("patient_id", "Utf8", "Patient covered.", fk="patient.patient_id"),
    _f("payer_id", "Utf8", "Insurance payer billed.", fk="payer.payer_id"),
    _f("facility_id", "Utf8", "Service location.", fk="facility.facility_id"),
    _f(
        "submitted_at",
        "DatetimeUTC",
        "When the claim was submitted to the payer.",
        ts=TsRole.occurred,
    ),
    _f(
        "adjudicated_at",
        "DatetimeUTC",
        "When the payer adjudicated the claim; null while submitted.",
        required=False,
        ts=TsRole.occurred,
    ),
    _f(
        "status",
        "Utf8",
        "Claim lifecycle status as of source_updated_at.",
        domain=CLAIM_STATUS_DOMAIN,
    ),
    _f("total_charge_cents", "Int64", "Sum of claim-line billed charges in USD cents."),
    _f(
        "total_allowed_cents",
        "Int64",
        "Sum of contracted allowed amounts in USD cents; null until adjudicated.",
        required=False,
    ),
    _f(
        "total_paid_cents",
        "Int64",
        "Sum of insurer paid amounts in USD cents; null until paid/closed.",
        required=False,
    ),
    uses=["A/R aging", "payer lag", "denial rate by payer"],
)

CLAIM_LINE = _spec(
    "claim_line",
    "revenue_system",
    LoadClass.entity,
    "One row per billed procedure line on an insurance claim (full image per status change).",
    (
        "Per-procedure claim line recording charge, contracted allowed amount,"
        " insurer payment and patient responsibility."
    ),
    "Inserted with the claim (status 'pending'); updated at adjudication to 'paid' or 'denied'.",
    "csv",
    _f("claim_line_id", "Utf8", "Claim line identifier (DCLL_ prefix).", pk=True),
    _f("claim_id", "Utf8", "Owning claim.", fk="claim.claim_id"),
    _f(
        "procedure_performed_id",
        "Utf8",
        "Performed procedure line billed.",
        fk="procedure_performed.procedure_performed_id",
    ),
    _f("charge_cents", "Int64", "Billed gross charge in USD cents."),
    _f(
        "allowed_cents",
        "Int64",
        "Contracted allowed amount in USD cents; null while pending.",
        required=False,
    ),
    _f(
        "insurer_paid_cents",
        "Int64",
        "Insurer payment in USD cents (0 when denied); null while pending.",
        required=False,
    ),
    _f(
        "patient_responsibility_cents",
        "Int64",
        "Patient share after adjudication in USD cents (0 for Medicaid); null while pending.",
        required=False,
    ),
    _f(
        "line_status",
        "Utf8",
        "Adjudication status of the line.",
        domain=CLAIM_LINE_STATUS_DOMAIN,
    ),
    _f(
        "denial_reason",
        "Utf8",
        "Reason code when line_status is 'denied'; null otherwise.",
        required=False,
        domain=DENIAL_REASON_DOMAIN,
    ),
    unique_keys=[["claim_id", "procedure_performed_id"]],
    uses=["adjudication analysis", "denials by procedure category", "patient vs insurer split"],
)

ADJUSTMENT = _spec(
    "adjustment",
    "revenue_system",
    LoadClass.event,
    "One row per financial adjustment posted to a performed procedure line.",
    (
        "Contractual write-offs, Medicaid denial write-offs, small-balance"
        " write-offs and self-pay courtesy adjustments."
    ),
    "Append-only; rows whose recorded_at falls in the batch window.",
    "ndjson",
    _f("adjustment_id", "Utf8", "Adjustment identifier (DADJ_ prefix).", pk=True),
    _f(
        "procedure_performed_id",
        "Utf8",
        "Charge line the adjustment reduces.",
        fk="procedure_performed.procedure_performed_id",
    ),
    _f(
        "claim_line_id",
        "Utf8",
        (
            "Associated claim line for contractual and denial adjustments;"
            " null for non-claim adjustments."
        ),
        required=False,
        fk="claim_line.claim_line_id",
    ),
    _f(
        "adjustment_type",
        "Utf8",
        "Kind of write-off or discount.",
        domain=ADJUSTMENT_TYPE_DOMAIN,
    ),
    _f(
        "amount_cents",
        "Int64",
        "Positive adjustment amount in USD cents that reduces the line's open balance.",
    ),
    _f(
        "posted_at",
        "DatetimeUTC",
        "When the adjustment was posted to the ledger.",
        ts=TsRole.occurred,
    ),
    uses=[
        "contractual write-offs by payer",
        "net collectible calculation",
        "ledger reconciliation",
    ],
)

PAYMENT = _spec(
    "payment",
    "revenue_system",
    LoadClass.event,
    "One row per posted payment transaction (insurance remittance or patient payment).",
    (
        "Cash receipts from insurers and patients; allocated to procedure lines"
        " via payment_allocation."
    ),
    "Append-only; rows whose recorded_at falls in the batch window.",
    "ndjson",
    _f("payment_id", "Utf8", "Payment identifier (DPMT_ prefix).", pk=True),
    _f("payer_type", "Utf8", "Source of funds.", domain=PAYER_TYPE_DOMAIN),
    _f(
        "payer_id",
        "Utf8",
        "Payer for insurance payments; null for patient payments.",
        required=False,
        fk="payer.payer_id",
    ),
    _f(
        "patient_id",
        "Utf8",
        "Patient the payment is on behalf of.",
        required=False,
        fk="patient.patient_id",
    ),
    _f(
        "claim_id",
        "Utf8",
        "Claim settled by an insurance payment; null for patient checkout/statement payments.",
        required=False,
        fk="claim.claim_id",
    ),
    _f("method", "Utf8", "Payment tender.", domain=PAYMENT_METHOD_DOMAIN),
    _f("amount_cents", "Int64", "Total payment received in USD cents (> 0)."),
    _f(
        "posted_at",
        "DatetimeUTC",
        "When the payment was posted to the ledger.",
        ts=TsRole.occurred,
    ),
    uses=["fact_payment", "net collections", "unapplied patient credit"],
)

PAYMENT_ALLOCATION = _spec(
    "payment_allocation",
    "revenue_system",
    LoadClass.event,
    "One row per allocation of a payment to a performed procedure charge line.",
    "Bridge table applying payment dollars to specific procedure lines without fanout.",
    "Append-only; rows whose recorded_at falls in the batch window.",
    "ndjson",
    _f(
        "payment_allocation_id",
        "Utf8",
        "Allocation identifier (DPAL_ prefix).",
        pk=True,
    ),
    _f("payment_id", "Utf8", "Payment being applied.", fk="payment.payment_id"),
    _f(
        "procedure_performed_id",
        "Utf8",
        "Charge line receiving the allocation.",
        fk="procedure_performed.procedure_performed_id",
    ),
    _f("amount_cents", "Int64", "Allocated amount in USD cents (> 0)."),
    _f(
        "posted_at",
        "DatetimeUTC",
        "When the allocation was posted.",
        ts=TsRole.occurred,
    ),
    uses=["line-level open balance", "service-cohort collections", "bridge_payment_allocation"],
)

REFUND = _spec(
    "refund",
    "revenue_system",
    LoadClass.event,
    "One row per patient overpayment refund.",
    (
        "Refunds of unapplied patient checkout credit after claim adjudication"
        " shows a lower patient share."
    ),
    "Append-only; rows whose recorded_at falls in the batch window.",
    "ndjson",
    _f("refund_id", "Utf8", "Refund identifier (DRFD_ prefix).", pk=True),
    _f(
        "payment_id",
        "Utf8",
        "Original patient payment being refunded (never exceeds its unapplied credit).",
        fk="payment.payment_id",
    ),
    _f("patient_id", "Utf8", "Refunded patient.", fk="patient.patient_id"),
    _f("amount_cents", "Int64", "Refund amount in USD cents (> 0)."),
    _f("reason", "Utf8", "Refund reason.", domain=REFUND_REASON_DOMAIN),
    _f(
        "posted_at",
        "DatetimeUTC",
        "When the refund was posted.",
        ts=TsRole.occurred,
    ),
    uses=["net collections (payments - refunds)", "credit balance resolution"],
)

# ---------------------------------------------------------------------------
# Registry

DENTAL_CATALOG: dict[str, DatasetSpec] = {
    spec.name: spec
    for spec in (
        REGION,
        FACILITY,
        FACILITY_HOURS,
        FACILITY_REGION_ASSIGNMENT,
        HOLIDAY_CALENDAR,
        PROCEDURE,
        PROCEDURE_ROLE_ELIGIBILITY,
        APPOINTMENT_STATUS,
        PAYER,
        FEE_SCHEDULE,
        LOCATION_TARGET,
        PROVIDER,
        PROVIDER_FACILITY_ASSIGNMENT,
        SCHEDULE_TEMPLATE,
        PROVIDER_AVAILABILITY,
        TIME_OFF,
        PATIENT,
        APPOINTMENT_REQUEST,
        APPOINTMENT,
        APPOINTMENT_EVENT,
        RECALL,
        ENCOUNTER,
        PROCEDURE_PERFORMED,
        TREATMENT_PLAN,
        TREATMENT_PLAN_ITEM,
        CLAIM,
        CLAIM_LINE,
        ADJUSTMENT,
        PAYMENT,
        PAYMENT_ALLOCATION,
        REFUND,
    )
}

ID_PREFIXES: dict[str, str] = {
    "region": "DREG_",
    "facility": "DFAC_",
    "facility_hours": "DFHR_",
    "facility_region_assignment": "DFRA_",
    "holiday_calendar": "DHOL_",
    "procedure": "DPRC_",
    "procedure_role_eligibility": "DPRE_",
    "appointment_status": "DAST_",
    "payer": "DPAY_",
    "fee_schedule": "DFEE_",
    "location_target": "DTGT_",
    "provider": "DPRV_",
    "provider_facility_assignment": "DPFA_",
    "schedule_template": "DSTM_",
    "provider_availability": "DPAV_",
    "time_off": "DTOF_",
    "patient": "DPAT_",
    "appointment_request": "DARQ_",
    "appointment": "DAPT_",
    "appointment_event": "DAEV_",
    "recall": "DRCL_",
    "encounter": "DENC_",
    "procedure_performed": "DPRF_",
    "treatment_plan": "DTPL_",
    "treatment_plan_item": "DTPI_",
    "claim": "DCLM_",
    "claim_line": "DCLL_",
    "adjustment": "DADJ_",
    "payment": "DPMT_",
    "payment_allocation": "DPAL_",
    "refund": "DRFD_",
}
