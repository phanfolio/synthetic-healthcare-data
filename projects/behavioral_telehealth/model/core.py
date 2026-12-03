"""Telehealth engine model: state stores, population, providers (PLAN M4).

Per-event state is dict stores in ``SimState.meta`` (JSON-native; instants as
epoch microseconds). The open-slot index is per-provider, sorted by start
instant — the indexed-availability design that replaces the legacy
scheduler's quadratic scan (N-1, M4-4).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from common.generators.person import PersonConfig, PersonGenerator
from common.simulation.rng import RNGManager
from common.utilities.ids import IdAllocator, slot_id

from ..catalog import ID_PREFIXES

US = 1_000_000

# ---------------------------------------------------------------------------
# State store names (dict/list stores inside SimState.meta)

PATIENTS = "patients"  # registry: patient_id -> row (synced to Parquet)
PANEL = "panel"  # warm-start panel follow-up state: patient_id -> row
INTAKES = "intakes"  # open intake episodes: intake_id -> row
REQUESTS = "requests"  # open scheduling requests: request_id -> row
WAITLIST = "waitlist"  # request_id -> row
SLOTS = "slots"  # slot_id -> row (open/published slots)
OPEN_BY_PROVIDER = "open_by_provider"  # provider_id -> {slot_id: start_us}
APPOINTMENTS = "appointments"  # appointment_id -> row (until day-of)
OFFERS = "offers"  # offer_id -> row
CLAIMS = "claims"  # claim_id -> row (open lifecycle)
COVERAGE = "coverage"  # patient_id -> active plan id
REMIT_DUE = "remit_due"  # payer_id -> [(claim_id, paid, adj, pr)]
FOLLOWUPS = "followups"  # pending follow-up requests to open on a day
WEEK_BOOKED = "week_booked"  # "provider_id|week_start" -> live booked appointments

HEAVY_KEYS = [PATIENTS]
PATIENTS_TABLE = "patients_registry"

STATE_TZ = {
    "NY": "America/New_York",
    "FL": "America/New_York",
    "IL": "America/Chicago",
    "TX": "America/Chicago",
    "CA": "America/Los_Angeles",
}


def ensure_state_stores(state: Any) -> None:
    meta = state.meta
    for key in (
        PATIENTS,
        PANEL,
        INTAKES,
        REQUESTS,
        WAITLIST,
        SLOTS,
        OPEN_BY_PROVIDER,
        APPOINTMENTS,
        OFFERS,
        CLAIMS,
        COVERAGE,
        REMIT_DUE,
        FOLLOWUPS,
        WEEK_BOOKED,
    ):
        meta.setdefault(
            key,
            {}
            if key
            in (
                PATIENTS,
                PANEL,
                INTAKES,
                REQUESTS,
                WAITLIST,
                SLOTS,
                OPEN_BY_PROVIDER,
                APPOINTMENTS,
                OFFERS,
                CLAIMS,
                COVERAGE,
                REMIT_DUE,
                WEEK_BOOKED,
            )
            else [],
        )
    meta.setdefault(FOLLOWUPS, [])


# ---------------------------------------------------------------------------
# Registry <-> Parquet sync (the only unbounded store; ADR-004)


def sync_state(state: Any) -> None:
    import polars as pl

    registry: dict[str, dict[str, Any]] = state.meta.pop(PATIENTS, {})
    rows = [
        {
            "patient_id": pid,
            "state": row.get("state", ""),
            "plan_id": row.get("plan_id", ""),
            "first_seen_us": int(row.get("first_seen_us", 0)),
            "no_show_propensity": float(row.get("no_show_propensity", 0.1)),
            "accept_base": float(row.get("accept_base", 0.5)),
        }
        for pid, row in registry.items()
    ]
    state.set_table(
        PATIENTS_TABLE,
        pl.DataFrame(
            rows,
            schema={
                "patient_id": pl.Utf8,
                "state": pl.Utf8,
                "plan_id": pl.Utf8,
                "first_seen_us": pl.Int64,
                "no_show_propensity": pl.Float64,
                "accept_base": pl.Float64,
            },
        ),
    )


def revive_state(state: Any) -> None:
    table = state.tables.get(PATIENTS_TABLE)
    registry: dict[str, dict[str, Any]] = {}
    if table is not None and table.height:
        for row in table.to_dicts():
            registry[row["patient_id"]] = {
                "state": row["state"],
                "plan_id": row["plan_id"],
                "first_seen_us": int(row["first_seen_us"]),
                "no_show_propensity": float(row["no_show_propensity"]),
                "accept_base": float(row["accept_base"]),
            }
    state.meta[PATIENTS] = registry


# ---------------------------------------------------------------------------
# Population (M4-3): new referrals + warm-start panel (D-2)


class Population:
    """New telehealth patients; the warm-start panel loads at go-live."""

    def __init__(self, config: dict[str, Any], rng: RNGManager) -> None:
        person_cfg = PersonConfig.model_validate(config["demographics"])
        self.people = PersonGenerator(
            rng.keyed("bt.person.pools"), person_cfg, rng.derive_seed("faker.person_pools")
        )

    def new_patient(self, ctx: Any, state: str, plan_id: str) -> dict[str, Any]:
        patient_id = IdAllocator(ctx.state.counters, "patient", ID_PREFIXES["patient"]).next_id()
        gen = ctx.keyed("bt.patient.demo", patient_id)
        sex = _weighted(gen, self.people.config.sex)
        race = _weighted(gen, self.people.config.race)
        weights = {g.label: g.weight for g in self.people.config.age_groups}
        label = _weighted(gen, weights)
        group = next(g for g in self.people.config.age_groups if g.label == label)
        age = int(gen.integers(group.min, group.max + 1))
        first_pool = self.people._first_male if sex == "M" else self.people._first_female
        first = str(first_pool[int(gen.integers(len(first_pool)))])
        last = str(self.people._last[int(gen.integers(len(self.people._last)))])
        now_us = ctx.now_us
        record = {
            "patient_id": patient_id,
            "first_name": first,
            "last_name": last,
            "sex": sex,
            "race": race,
            "age": age,
            "state": state,
            "zip": f"{int(gen.integers(10000, 99999))}",
            "timezone": STATE_TZ[state],
            "contact_preference": str(gen.choice(["sms", "email", "phone"], p=[0.5, 0.3, 0.2])),
            "language": "english",
            "preferred_times": '{"weekday": "any", "daypart": "any"}',
            "provider_preferences": '{"language": "english"}',
            "source_created_at": _dt(now_us),
            "source_updated_at": _dt(now_us),
        }
        ctx.state.meta[PATIENTS][patient_id] = {
            "state": state,
            "plan_id": plan_id,
            "first_seen_us": now_us,
            "no_show_propensity": round(float(gen.beta(2.0, 10.0)), 4),
            "accept_base": round(float(gen.beta(4.0, 4.0)), 4),
        }
        ctx.state.meta[COVERAGE][patient_id] = plan_id
        return record


def _weighted(gen: Any, weights: dict[str, float]) -> str:
    names = list(weights)
    total = sum(weights.values())
    return str(names[int(gen.choice(len(names), p=[weights[n] / total for n in names]))])


def _dt(us: int) -> datetime:
    return datetime.fromtimestamp(us / US, tz=UTC)


# ---------------------------------------------------------------------------
# Provider network (M4-2): built at day 0 from config


def build_provider_network(ctx: Any, params: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Providers with licenses, network participation, capacity, templates.

    Returns day-0 rows for provider/specialty/service/license/network/
    credentialing/employment/capacity/template entities and wires the
    eligibility caches in state.meta.
    """
    config = params["providers"]
    states = params["states"]
    plans = [p["plan_id"] for p in params["plans_rows"]]
    day0 = ctx.day
    rows: dict[str, list[dict[str, Any]]] = {
        k: []
        for k in (
            "provider",
            "provider_specialty",
            "provider_service",
            "state_license",
            "credentialing_application",
            "network_participation",
            "provider_employment",
            "provider_capacity",
            "schedule_template",
        )
    }
    ctx.state.meta.setdefault("providers", {})
    ctx.state.meta.setdefault("licenses", {})  # provider -> {state: (eff, exp)}
    ctx.state.meta.setdefault("network", {})  # provider -> {plan_id: eff_date}
    ctx.state.meta.setdefault("provider_services", {})  # provider -> [services]
    ctx.state.meta.setdefault("provider_states", {})  # provider -> [states]
    ctx.state.meta.setdefault("accepting_new", {})  # provider -> bool
    gen_cfg = config
    # Snapshot-class source timestamps (landing contract): the record's natural
    # creation instant where one exists, else the emission instant; unchanged
    # rows have updated == created. No RNG involved.
    emitted = ctx.now

    def stamp(created: Any = None) -> dict[str, Any]:
        at = emitted if created is None else created
        return {"source_created_at": at, "source_updated_at": at}

    for _i in range(gen_cfg["count"]):
        provider_id = IdAllocator(ctx.state.counters, "provider", ID_PREFIXES["provider"]).next_id()
        gen = ctx.keyed("bt.provider", provider_id)
        home_state = str(gen.choice(states))
        gender = str(gen.choice(["M", "F"]))
        name = f"Dr. {int(ctx.keyed('bt.provider.name', provider_id).integers(1, 999)):03d}"
        licensed_states = sorted(
            set(
                [
                    home_state,
                    str(gen.choice(states)),
                    str(gen.choice(states)),
                ]
            )
        )
        specialty = "psychiatry" if gen.random() < 0.6 else "psychiatric_np"
        credential = "MD" if specialty == "psychiatry" else "PMHNP"
        employment = "active"
        hired_at = _dt(to_us_safe(ctx, day0 - timedelta(days=365), 9))
        accepting = bool(gen.random() < 0.8)
        languages = '["english"]'
        rows["provider"].append(
            {
                "provider_id": provider_id,
                "name": name,
                "specialty": specialty,
                "credential": credential,
                "gender": gender,
                "languages": languages,
                "home_state": home_state,
                "timezone": STATE_TZ[home_state],
                "accepting_new_patients": accepting,
                "employment_status": employment,
                **stamp(hired_at),
            }
        )
        rows["provider_specialty"].append(
            {
                "provider_specialty_id": f"TSPE_{provider_id[-8:]}01",
                "provider_id": provider_id,
                "specialty": specialty,
                **stamp(hired_at),
            }
        )
        services = ["medication_management", "therapy"]
        for service in services:
            rows["provider_service"].append(
                {
                    "provider_service_id": f"TSVC_{provider_id[-8:]}{service[:2]}",
                    "provider_id": provider_id,
                    "service": service,
                    "age_population": "adult",
                    "condition_focus": str(
                        gen.choice(["anxiety", "depression", "adhd", "bipolar", "other"])
                    ),
                    **stamp(hired_at),
                }
            )
        ctx.state.meta["provider_services"][provider_id] = services
        lic_eff = day0 - timedelta(days=int(gen.integers(30, 720)))
        lic_exp = day0 + timedelta(days=int(gen.integers(180, 900)))
        ctx.state.meta["licenses"][provider_id] = {}
        for st in licensed_states:
            license_number = f"LIC{int(gen.integers(10**5, 10**6))}"
            rows["state_license"].append(
                {
                    "license_id": IdAllocator(
                        ctx.state.counters, "state_license", ID_PREFIXES["state_license"]
                    ).next_id(),
                    "provider_id": provider_id,
                    "state": st,
                    "license_number": license_number,
                    "effective_date": lic_eff,
                    "expiration_date": lic_exp,
                    "status": "active",
                    **stamp(_dt(to_us_safe(ctx, lic_eff, 9))),
                }
            )
            ctx.state.meta["licenses"][provider_id][st] = (
                lic_eff.isoformat(),
                lic_exp.isoformat(),
            )
        ctx.state.meta["provider_states"][provider_id] = licensed_states
        ctx.state.meta["accepting_new"][provider_id] = accepting
        # Network participation: most plans, effective-dated.
        ctx.state.meta["network"][provider_id] = {}
        for plan_id in plans:
            if gen.random() < 0.75:
                eff = day0 - timedelta(days=int(gen.integers(30, 720)))
                rows["network_participation"].append(
                    {
                        "participation_id": IdAllocator(
                            ctx.state.counters,
                            "network_participation",
                            ID_PREFIXES["network_participation"],
                        ).next_id(),
                        "provider_id": provider_id,
                        "plan_id": plan_id,
                        "effective_date": eff,
                        "termination_date": None,
                        **stamp(_dt(to_us_safe(ctx, eff, 9))),
                    }
                )
                ctx.state.meta["network"][provider_id][plan_id] = eff.isoformat()
            else:
                # Credentialing in progress: effective later.
                submitted = day0 - timedelta(days=int(gen.integers(1, 30)))
                eff = day0 + timedelta(days=int(gen.integers(60, 120)))
                rows["credentialing_application"].append(
                    {
                        "credentialing_application_id": IdAllocator(
                            ctx.state.counters,
                            "credentialing_application",
                            ID_PREFIXES["credentialing_application"],
                        ).next_id(),
                        "provider_id": provider_id,
                        "plan_id": plan_id,
                        "submitted_at": _dt(to_us_safe(ctx, submitted, 12)),
                        "effective_date": eff,
                        "decided_at": _dt(to_us_safe(ctx, eff, 12)),
                        "status": "submitted",
                        **stamp(_dt(to_us_safe(ctx, submitted, 9))),
                    }
                )
        rows["provider_employment"].append(
            {
                "provider_employment_id": IdAllocator(
                    ctx.state.counters, "provider_employment", ID_PREFIXES["provider_employment"]
                ).next_id(),
                "provider_id": provider_id,
                "status": "active",
                "started_at": _dt(to_us_safe(ctx, day0 - timedelta(days=365), 9)),
                "ended_at": None,
                **stamp(hired_at),
            }
        )
        # Weekly capacity rows for every week the rolling slot horizon touches
        # (day 0 .. day 0 + horizon); the daily hook adds each later week.
        week_start = day0 - timedelta(days=day0.weekday())
        weekly_cap = int(gen.integers(gen_cfg["min_weekly"], gen_cfg["max_weekly"] + 1))
        ctx.state.meta.setdefault("weekly_caps", {})[provider_id] = weekly_cap
        ctx.state.meta.setdefault("new_patient_quota", {})[provider_id] = max(2, weekly_cap // 6)
        horizon_days = int(params["scheduling"]["rolling_horizon_days"])
        last_week = day0 + timedelta(days=horizon_days)
        last_week -= timedelta(days=last_week.weekday())
        w = 0
        while week_start + timedelta(days=7 * w) <= last_week:
            rows["provider_capacity"].append(
                capacity_row(ctx, provider_id, week_start + timedelta(days=7 * w), params)
            )
            w += 1
        # Schedule template: 4 weekdays, 8:00-17:00 local, two visit types.
        for weekday in (0, 1, 2, 3, 4)[: int(gen.integers(3, 6))]:
            for vt, minutes in (("new_eval", 60), ("follow_up", 30), ("therapy", 50)):
                start_minute = 8 * 60
                end_minute = 17 * 60
                rows["schedule_template"].append(
                    {
                        "template_id": f"TTMP_{provider_id[-8:]}{weekday}{vt[:2]}",
                        "provider_id": provider_id,
                        "weekday": weekday + 1,
                        "start_minute": start_minute,
                        "end_minute": end_minute,
                        "visit_type": vt,
                        **stamp(),
                    }
                )
                ctx.state.meta.setdefault("templates", []).append(
                    {
                        "provider_id": provider_id,
                        "weekday": weekday + 1,
                        "start_minute": start_minute,
                        "end_minute": end_minute,
                        "visit_type": vt,
                        "minutes": minutes,
                    }
                )
    return rows


def capacity_row(
    ctx: Any, provider_id: str, week_start: Any, params: dict[str, Any]
) -> dict[str, Any]:
    """One ``provider_capacity`` row; limits mirror what the booking counter enforces."""
    return {
        "provider_capacity_id": IdAllocator(
            ctx.state.counters, "provider_capacity", ID_PREFIXES["provider_capacity"]
        ).next_id(),
        "provider_id": provider_id,
        "week_start": week_start,
        "weekly_cap": ctx.state.meta["weekly_caps"][provider_id],
        "new_patient_quota": ctx.state.meta["new_patient_quota"][provider_id],
        "panel_cap": params["providers"]["panel_cap"],
        "source_created_at": ctx.now,
        "source_updated_at": ctx.now,
    }


def to_us_safe(ctx: Any, day: Any, hour: int) -> int:
    from datetime import time as _time

    return int(ctx.local_dt(day, _time(hour, 0)).timestamp() * US)


# ---------------------------------------------------------------------------
# Slot index (M4-4): the N-1 fix


def shortage_key(spec: Any) -> str:
    return f"{spec.name}|{spec.start.isoformat()}"


def shortage_providers(ctx: Any, spec: Any) -> list[str]:
    """Providers a ``provider_shortage`` scenario takes offline (deterministic, memoised).

    A keyed ``magnitude`` share of the (optionally ``targets``-filtered) providers,
    drawn from a NEW keyed stream so no existing draw moves (ADR-003).
    """
    memo = ctx.state.meta.setdefault("shortage_sets", {})
    key = shortage_key(spec)
    if key not in memo:
        providers = ctx.state.meta["providers"]
        eligible = sorted(
            pid
            for pid, meta in providers.items()
            if all(
                str(meta.get(tk, meta.get(f"home_{tk}"))) == str(tv)
                for tk, tv in spec.targets.items()
            )
        )
        count = min(len(eligible), round(len(eligible) * spec.magnitude))
        gen = ctx.keyed("bt.shortage", key)
        picked = gen.choice(len(eligible), size=count, replace=False) if count else []
        memo[key] = sorted(eligible[int(i)] for i in picked)
    return list(memo[key])


def provider_unavailable(ctx: Any, provider_id: str, day: Any) -> bool:
    """True when a ``provider_shortage`` is live today and covers slot ``day`` for this provider.

    Slots published before the window opens exist until the scenario starts
    (then they are withdrawn), so the check also requires ``ctx.day`` active.
    """
    for spec in ctx.run.scenarios:
        if (
            spec.kind == "provider_shortage"
            and spec.active_on(ctx.day)
            and spec.active_on(day)
            and provider_id in shortage_providers(ctx, spec)
        ):
            return True
    return False


def publish_slots_for_day(ctx: Any, provider_id: str, day: Any, params: dict[str, Any]) -> int:
    """Publish one day's slots for a provider (rolling horizon entry).

    Slots are content-derived (ADR-009) and land in the per-provider open
    index, sorted by start — routing seeks into this index, never scans.
    """
    from zoneinfo import ZoneInfo

    if provider_unavailable(ctx, provider_id, day):
        return 0
    templates = [
        t
        for t in ctx.state.meta.get("templates", [])
        if t["provider_id"] == provider_id and t["weekday"] == day.isoweekday()
    ]
    if not templates:
        return 0
    time_off = ctx.state.meta.get("time_off", {}).get(provider_id, [])
    tz = ZoneInfo(STATE_TZ[ctx.state.meta["providers"][provider_id]["home_state"]])
    slots_meta = ctx.state.meta[SLOTS]
    open_index = ctx.state.meta[OPEN_BY_PROVIDER].setdefault(provider_id, {})
    published = 0
    for template in templates:
        minute = template["start_minute"]
        while minute + template["minutes"] <= template["end_minute"]:
            local_start = datetime.combine(day, _minute_time(minute), tzinfo=tz)
            local_us = int(local_start.astimezone(UTC).timestamp() * US)
            if any(off_start <= local_us < off_end for off_start, off_end in time_off):
                minute += template["minutes"]
                continue
            start_us = local_us
            sid = slot_id(provider_id, local_start.astimezone(UTC))
            if sid in slots_meta:
                minute += template["minutes"]
                continue
            end_us = start_us + template["minutes"] * 60 * US
            slots_meta[sid] = {
                "slot_id": sid,
                "provider_id": provider_id,
                "visit_type": template["visit_type"],
                "start_us": start_us,
                "end_us": end_us,
                "status": "published",
            }
            open_index[sid] = start_us
            ctx.emit(
                "slot",
                {
                    "slot_id": sid,
                    "provider_id": provider_id,
                    "visit_type": template["visit_type"],
                    "start_at": _dt(start_us),
                    "end_at": _dt(end_us),
                    "published_at": ctx.now,
                    "status": "published",
                    "source_created_at": ctx.now,
                    "source_updated_at": ctx.now,
                },
            )
            _emit_slot_event(ctx, sid, "published", ctx.now_us)
            published += 1
            minute += template["minutes"]
    del params
    return published


def _minute_time(minute: int):
    from datetime import time

    return time(minute // 60, minute % 60)


def _emit_slot_image(ctx: Any, slot: dict[str, Any], status: str) -> None:
    """The slot entity image after a status change (§9.3: state matches)."""
    now = ctx.now
    ctx.emit(
        "slot",
        {
            "slot_id": slot["slot_id"],
            "provider_id": slot["provider_id"],
            "visit_type": slot["visit_type"],
            "start_at": _dt(slot["start_us"]),
            "end_at": _dt(slot["end_us"]),
            "published_at": now,
            "status": status,
            "source_created_at": now,
            "source_updated_at": now,
        },
    )


def _emit_slot_event(ctx: Any, slot_id: str, event_type: str, occurred_us: int) -> None:
    ctx.emit(
        "slot_event",
        {
            "slot_event_id": IdAllocator(
                ctx.state.counters, "slot_event", ID_PREFIXES["slot_event"]
            ).next_id(),
            "slot_id": slot_id,
            "event_type": event_type,
            "occurred_at": _dt(occurred_us),
            "recorded_at": _dt(occurred_us),
        },
    )


def week_key(ctx: Any, provider_id: str, start_us: int) -> str:
    """Capacity-week key: provider-local Monday of the slot start (as ``provider_capacity``)."""
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(ctx.state.meta["providers"][provider_id]["timezone"])
    local_day = datetime.fromtimestamp(start_us / US, tz=tz).date()
    return f"{provider_id}|{(local_day - timedelta(days=local_day.weekday())).isoformat()}"


def week_is_full(ctx: Any, provider_id: str, start_us: int) -> bool:
    """True when the provider's weekly cap is already used up for the slot's week."""
    cap = ctx.state.meta.get("weekly_caps", {}).get(provider_id)
    if cap is None:
        return False
    return (
        int(ctx.state.meta.setdefault(WEEK_BOOKED, {}).get(week_key(ctx, provider_id, start_us), 0))
        >= cap
    )


def unbook_week(ctx: Any, provider_id: str, start_us: int) -> None:
    """Release one booking from the provider-week counter (cancelled appointment)."""
    booked = ctx.state.meta.setdefault(WEEK_BOOKED, {})
    key = week_key(ctx, provider_id, start_us)
    if booked.get(key, 0) > 0:
        booked[key] -= 1


def book_slot(ctx: Any, slot_id: str) -> None:
    slot = ctx.state.meta[SLOTS][slot_id]
    slot["status"] = "booked"
    provider_id = slot["provider_id"]
    key = week_key(ctx, provider_id, slot["start_us"])
    booked = ctx.state.meta.setdefault(WEEK_BOOKED, {})
    booked[key] = booked.get(key, 0) + 1
    ctx.state.meta[OPEN_BY_PROVIDER].get(provider_id, {}).pop(slot_id, None)
    _emit_slot_event(ctx, slot_id, "booked", ctx.now_us)
    _emit_slot_image(ctx, slot, "booked")


def block_slot(ctx: Any, slot_id: str) -> None:
    """Withdraw a slot (provider unavailable): out of the open index, never reopened."""
    slot = ctx.state.meta[SLOTS].get(slot_id)
    if slot is None:
        return
    slot["status"] = "blocked"
    ctx.state.meta[OPEN_BY_PROVIDER].get(slot["provider_id"], {}).pop(slot_id, None)
    _emit_slot_event(ctx, slot_id, "blocked", ctx.now_us)
    _emit_slot_image(ctx, slot, "blocked")


def release_slot(ctx: Any, slot_id: str) -> None:
    slot = ctx.state.meta[SLOTS].get(slot_id)
    if slot is None:
        return
    slot["status"] = "released"
    ctx.state.meta[OPEN_BY_PROVIDER].setdefault(slot["provider_id"], {})[slot_id] = slot["start_us"]
    _emit_slot_event(ctx, slot_id, "released", ctx.now_us)
    _emit_slot_image(ctx, slot, "released")
