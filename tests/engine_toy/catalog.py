"""Toy project catalog: a 2-server queue (PLAN M2-2).

Small enough to reason about, complete enough to exercise every engine
contract: event classes with occurred/recorded pairs, a snapshot class on a
weekly cadence, a reference class seeded on day 0, latent outputs, lifecycle
tracking and defect injection.
"""

from __future__ import annotations

from common.schemas.dataset import DatasetSpec, FieldSpec, LoadClass, TsRole


def _f(
    name: str,
    dtype: str,
    description: str,
    *,
    required: bool = True,
    pk: bool = False,
    fk: str | None = None,
    ts: TsRole | None = None,
    domain: list[str] | None = None,
) -> FieldSpec:
    return FieldSpec(
        name=name,
        dtype=dtype,
        description=description,
        required=required,
        primary_key=pk,
        foreign_key=fk,
        ts_role=ts,
        domain=domain,
    )


WIDGET = DatasetSpec(
    name="widget",
    source_system="toy_system",
    load_class=LoadClass.reference,
    grain="One row per widget in the toy inventory.",
    business_purpose="Reference inventory the toy queue draws work items from.",
    update_behavior="Day 0 full image; re-delivered only on change.",
    known_imperfections=[],
    downstream_uses=["toy analytics"],
    native_format="csv",
    status="implemented",
    fields=[
        _f("widget_id", "Utf8", "Widget identifier (TOYW_ prefix).", pk=True),
        _f("name", "Utf8", "Widget name."),
        _f("weight_g", "Int32", "Widget weight in grams."),
    ],
)

ARRIVAL = DatasetSpec(
    name="arrival",
    source_system="toy_system",
    load_class=LoadClass.event,
    grain="One row per customer arrival.",
    business_purpose="Demand side of the toy queue.",
    update_behavior="Append-only; rows whose recorded_at falls in the batch window.",
    known_imperfections=[],
    downstream_uses=["toy analytics"],
    native_format="ndjson",
    status="implemented",
    fields=[
        _f("arrival_id", "Utf8", "Arrival identifier (TOYA_ prefix).", pk=True),
        _f("widget_id", "Utf8", "Widget the arrival wants.", fk="widget.widget_id"),
        _f(
            "occurred_at",
            "DatetimeUTC",
            "When the customer arrived.",
            ts=TsRole.occurred,
        ),
        _f(
            "recorded_at",
            "DatetimeUTC",
            "When the toy system wrote the arrival.",
            ts=TsRole.recorded,
        ),
    ],
)

SERVICE = DatasetSpec(
    name="service",
    source_system="toy_system",
    load_class=LoadClass.event,
    grain="One row per completed service.",
    business_purpose="Service side of the toy queue (which server, how long).",
    update_behavior="Append-only; rows whose recorded_at falls in the batch window.",
    known_imperfections=[],
    downstream_uses=["toy analytics"],
    native_format="ndjson",
    status="implemented",
    fields=[
        _f("service_id", "Utf8", "Service identifier (TOYS_ prefix).", pk=True),
        _f("arrival_id", "Utf8", "Served arrival.", fk="arrival.arrival_id"),
        _f("server_id", "Utf8", "Which server handled the job.", domain=["SRV_1", "SRV_2"]),
        _f("duration_minutes", "Int32", "Minutes the service took."),
        _f(
            "occurred_at",
            "DatetimeUTC",
            "When the service completed.",
            ts=TsRole.occurred,
        ),
        _f(
            "recorded_at",
            "DatetimeUTC",
            "When the toy system wrote the completion.",
            ts=TsRole.recorded,
        ),
    ],
)

QUEUE_SNAPSHOT = DatasetSpec(
    name="queue_snapshot",
    source_system="toy_system",
    load_class=LoadClass.snapshot,
    grain="One row per snapshot day.",
    business_purpose="Queue depth on the snapshot cadence (weekly).",
    update_behavior="Full image weekly and on day 0.",
    known_imperfections=[],
    downstream_uses=["toy analytics"],
    native_format="csv",
    status="implemented",
    snapshot_cadence="weekly",
    snapshot_mode="periodic_row",  # one new row per week; history must not be re-sent
    fields=[
        _f("queue_snapshot_id", "Utf8", "Snapshot identifier (TOYQ_ prefix).", pk=True),
        _f("snapshot_date", "Date", "Business date of the snapshot."),
        _f("depth", "Int32", "Customers waiting at end of day."),
        _f(
            "source_created_at",
            "DatetimeUTC",
            "First write of the snapshot row.",
            ts=TsRole.source_created,
        ),
        _f(
            "source_updated_at",
            "DatetimeUTC",
            "Last write of the snapshot row.",
            ts=TsRole.source_updated,
        ),
    ],
)

TOY_CATALOG: dict[str, DatasetSpec] = {
    spec.name: spec for spec in (WIDGET, ARRIVAL, SERVICE, QUEUE_SNAPSHOT)
}

ID_PREFIXES: dict[str, str] = {
    "widget": "TOYW_",
    "arrival": "TOYA_",
    "service": "TOYS_",
    "queue_snapshot": "TOYQ_",
}
