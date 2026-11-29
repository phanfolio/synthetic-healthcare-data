"""Ruff lint exemptions and shared schema catalog (transitional).

The hospital legacy specs were removed with the legacy pipeline (M3); the
behavioral legacy specs remain until the telehealth port (M4), after which
this module is deleted (ADR-010: catalogs live per project).
"""

from __future__ import annotations

from .dataset import DatasetSpec, FieldSpec


def _f(name: str, dtype: str, *, required: bool = True, pk: bool = False) -> FieldSpec:
    return FieldSpec(name=name, dtype=dtype, required=required, primary_key=pk)


def _spec(name: str, source_system: str, *fields: FieldSpec) -> DatasetSpec:
    return DatasetSpec(name=name, source_system=source_system, fields=list(fields))


# Behavioral telehealth entities. Primary keys and required fields are declared
# for validation; foreign keys are checked separately in the pipeline so they
# can be made tolerant of columns added by other generators.
BEHAVIORAL_SPECS: dict[str, DatasetSpec] = {
    name: spec
    for name, spec in {
        "payer": _spec(
            "payer",
            "insurance_system",
            _f("payer_id", "Utf8", pk=True),
            _f("name", "Utf8"),
        ),
        "plan": _spec(
            "plan",
            "insurance_system",
            _f("plan_id", "Utf8", pk=True),
            _f("payer_id", "Utf8"),
            _f("name", "Utf8"),
        ),
        "provider": _spec(
            "provider",
            "credentialing_system",
            _f("provider_id", "Utf8", pk=True),
            _f("name", "Utf8"),
            _f("specialty", "Utf8"),
            _f("max_weekly_appointments", "Int64"),
        ),
        "state_license": _spec(
            "state_license",
            "credentialing_system",
            _f("provider_id", "Utf8"),
            _f("state", "Utf8"),
            _f("license_number", "Utf8"),
            _f("effective_date", "Date"),
            _f("expiration_date", "Date"),
        ),
        "network_participation": _spec(
            "network_participation",
            "credentialing_system",
            _f("provider_id", "Utf8"),
            _f("plan_id", "Utf8"),
            _f("effective_date", "Date"),
            _f("termination_date", "Date", required=False),
        ),
        "patient": _spec(
            "patient",
            "intake_system",
            _f("patient_id", "Utf8", pk=True),
            _f("first_name", "Utf8"),
            _f("last_name", "Utf8"),
            _f("sex", "Utf8"),
            _f("race", "Utf8"),
            _f("age", "Int64"),
            _f("state", "Utf8"),
            _f("phone", "Utf8"),
            _f("email", "Utf8"),
        ),
        "patient_coverage": _spec(
            "patient_coverage",
            "insurance_system",
            _f("patient_id", "Utf8"),
            _f("plan_id", "Utf8"),
            _f("effective_date", "Date"),
            _f("termination_date", "Date", required=False),
        ),
        "intake": _spec(
            "intake",
            "intake_system",
            _f("intake_id", "Utf8", pk=True),
            _f("patient_id", "Utf8"),
            _f("referral_date", "Date"),
            _f("referral_source", "Utf8"),
            _f("presenting_concern", "Utf8"),
            _f("service_needed", "Utf8"),
            _f("intake_status", "Utf8"),
            _f("completion_date", "Date", required=False),
        ),
        "provider_schedule": _spec(
            "provider_schedule",
            "scheduling_system",
            _f("provider_id", "Utf8"),
            _f("day_of_week", "Int64"),
            _f("start_minute", "Int64"),
            _f("end_minute", "Int64"),
        ),
        "time_off": _spec(
            "time_off",
            "scheduling_system",
            _f("provider_id", "Utf8"),
            _f("start_date", "Date"),
            _f("end_date", "Date"),
        ),
        "appointment_slot": _spec(
            "appointment_slot",
            "scheduling_system",
            _f("slot_id", "Utf8", pk=True),
            _f("provider_id", "Utf8"),
            _f("slot_start", "Datetime"),
            _f("slot_end", "Datetime"),
            _f("status", "Utf8"),
        ),
        "scheduling_request": _spec(
            "scheduling_request",
            "scheduling_system",
            _f("request_id", "Utf8", pk=True),
            _f("intake_id", "Utf8"),
            _f("patient_id", "Utf8"),
            _f("state", "Utf8"),
            _f("plan_id", "Utf8", required=False),
            _f("service", "Utf8"),
            _f("requested_at", "Date"),
            _f("disposition", "Utf8"),
            _f("provider_id", "Utf8", required=False),
        ),
        "appointment": _spec(
            "appointment",
            "scheduling_system",
            _f("appointment_id", "Utf8", pk=True),
            _f("request_id", "Utf8"),
            _f("patient_id", "Utf8"),
            _f("provider_id", "Utf8"),
            _f("slot_id", "Utf8"),
            _f("scheduled_start", "Datetime"),
            _f("scheduled_end", "Datetime"),
            _f("status", "Utf8"),
        ),
        "appointment_status_history": _spec(
            "appointment_status_history",
            "scheduling_system",
            _f("appointment_id", "Utf8"),
            _f("status", "Utf8"),
            _f("at", "Datetime"),
        ),
        "encounter": _spec(
            "encounter",
            "ehr_system",
            _f("encounter_id", "Utf8", pk=True),
            _f("appointment_id", "Utf8"),
            _f("patient_id", "Utf8"),
            _f("provider_id", "Utf8"),
            _f("encounter_date", "Datetime"),
            _f("service", "Utf8"),
            _f("presenting_concern", "Utf8"),
        ),
        "assessment": _spec(
            "assessment",
            "ehr_system",
            _f("assessment_id", "Utf8", pk=True),
            _f("encounter_id", "Utf8"),
            _f("patient_id", "Utf8"),
            _f("assessment_type", "Utf8"),
            _f("score", "Int64"),
            _f("assessed_at", "Datetime"),
        ),
        "claim": _spec(
            "claim",
            "revenue_system",
            _f("claim_id", "Utf8", pk=True),
            _f("encounter_id", "Utf8"),
            _f("patient_id", "Utf8"),
            _f("provider_id", "Utf8"),
            _f("plan_id", "Utf8", required=False),
            _f("total_charge", "Float64"),
            _f("status", "Utf8"),
            _f("submitted_date", "Datetime"),
        ),
        "claim_line": _spec(
            "claim_line",
            "revenue_system",
            _f("claim_line_id", "Utf8", pk=True),
            _f("claim_id", "Utf8"),
            _f("service_code", "Utf8"),
            _f("charge", "Float64"),
        ),
        "claim_event": _spec(
            "claim_event",
            "revenue_system",
            _f("claim_id", "Utf8"),
            _f("event_type", "Utf8"),
            _f("at", "Datetime"),
            _f("amount", "Float64"),
            _f("denial_reason", "Utf8", required=False),
        ),
        "payment": _spec(
            "payment",
            "revenue_system",
            _f("payment_id", "Utf8", pk=True),
            _f("claim_id", "Utf8"),
            _f("amount", "Float64"),
            _f("paid_at", "Datetime"),
        ),
    }.items()
}
