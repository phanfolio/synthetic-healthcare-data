"""Organization, reference data and budget targets (M1).

Pure helpers compute calendars and target values from the validated config;
``OrgFlows`` emits rows on day 0 and on the days things change (a location is
announced or opens, a region reassignment is published, a budget is
published).

State kept in ``SimState.meta[ORG]`` is JSON-native (ADR-004) and holds only
what cannot be recomputed from config: the instants rows were first written
(``source_created_at`` must survive updates), the current region assignment
per location and which budget years have been published.
"""

from __future__ import annotations

import calendar
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from common.engine.engine import Ctx
from common.utilities.ids import IdAllocator

from ..catalog import APPOINTMENT_STATUS_CODES, ID_PREFIXES, METRIC_CODE_DOMAIN, METRIC_UNITS
from ..config.models import DentalEngineConfig, Facility

ORG = "org"
#: Local hour at which master-data changes are written to the source systems.
MASTER_DATA_HOUR = 8


# ---------------------------------------------------------------------------
# identifiers (stable, derived from config order; ADR-009)


def facility_id(index: int) -> str:
    return f"{ID_PREFIXES['facility']}{index + 1:08d}"


def region_id(index: int) -> str:
    return f"{ID_PREFIXES['region']}{index + 1:08d}"


def procedure_id(index: int) -> str:
    return f"{ID_PREFIXES['procedure']}{index + 1:08d}"


def payer_id(index: int) -> str:
    return f"{ID_PREFIXES['payer']}{index + 1:08d}"


def _alloc(ctx: Ctx, entity: str) -> IdAllocator:
    return IdAllocator(ctx.state.counters, entity, ID_PREFIXES[entity])


# ---------------------------------------------------------------------------
# calendar helpers


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    last = date(year, month, calendar.monthrange(year, month)[1])
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(day: date) -> date:
    """Fixed-date holidays on a weekend are observed on Friday / Monday."""
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def holidays_for_year(year: int, keys: list[str]) -> list[tuple[date, str]]:
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    rules: dict[str, tuple[date, str]] = {
        "new_years_day": (_observed(date(year, 1, 1)), "New Year's Day"),
        "memorial_day": (_last_weekday(year, 5, 0), "Memorial Day"),
        "independence_day": (_observed(date(year, 7, 4)), "Independence Day"),
        "labor_day": (_nth_weekday(year, 9, 0, 1), "Labor Day"),
        "thanksgiving": (thanksgiving, "Thanksgiving Day"),
        "day_after_thanksgiving": (thanksgiving + timedelta(days=1), "Day after Thanksgiving"),
        "christmas_day": (_observed(date(year, 12, 25)), "Christmas Day"),
    }
    return sorted(rules[k] for k in keys)


def holiday_dates(cfg: DentalEngineConfig, start: date) -> set[date]:
    org = cfg.organization
    out: set[date] = set()
    for year in range(start.year, start.year + org.holiday_years_ahead + 1):
        out.update(d for d, _ in holidays_for_year(year, org.holidays))
    return out


def _hours_minutes(open_: str, close: str) -> int:
    oh, om = (int(x) for x in open_.split(":"))
    ch, cm = (int(x) for x in close.split(":"))
    return (ch * 60 + cm) - (oh * 60 + om)


def open_hours_in_month(
    cfg: DentalEngineConfig, fac: Facility, year: int, month: int, holidays: set[date]
) -> float:
    """Scheduled open hours for a location in a month (closures and pre-opening excluded)."""
    by_weekday = {
        row.weekday: _hours_minutes(row.open, row.close)
        for row in cfg.organization.hours_profiles[fac.hours]
    }
    minutes = 0
    for dom in range(1, calendar.monthrange(year, month)[1] + 1):
        day = date(year, month, dom)
        if day < fac.opening_date or day in holidays:
            continue
        minutes += by_weekday.get(day.weekday(), 0)
    return minutes / 60.0


def months_since_open(fac: Facility, year: int, month: int) -> int:
    return (year - fac.opening_date.year) * 12 + (month - fac.opening_date.month)


# ---------------------------------------------------------------------------
# budget targets


def target_values(
    cfg: DentalEngineConfig,
    fac: Facility,
    year: int,
    month: int,
    *,
    start_year: int,
    holidays: set[date],
    noise: float,
) -> dict[str, int]:
    """Planned monthly KPIs for one location, from planning assumptions only.

    ``noise`` is the location-month budgeting adjustment (a multiplier near 1).
    """
    t = cfg.targets
    hours = open_hours_in_month(cfg, fac, year, month, holidays)
    idx = months_since_open(fac, year, month)
    ramp = t.ramp_by_month[idx] if 0 <= idx < len(t.ramp_by_month) else 1.0
    growth = t.annual_growth ** (year - start_year)
    visits = round(
        fac.operatories
        * hours
        * t.planned_visits_per_operatory_hour
        * ramp
        * t.monthly_factors[month - 1]
        * growth
        * noise
    )
    production = visits * t.planned_production_per_visit
    return {
        "gross_production": production,
        "net_collections": round(production * t.planned_collection_ratio),
        "completed_visits": visits,
        "new_patients": round(visits * t.planned_new_patient_share),
    }


def budget_publish_date(cfg: DentalEngineConfig, budget_year: int) -> date:
    mm, dd = (int(x) for x in cfg.targets.publish_month_day.split("-"))
    return date(budget_year - 1, mm, dd)


# ---------------------------------------------------------------------------
# emitting flows


class OrgFlows:
    """Emits organization, reference and budget rows."""

    def __init__(self, cfg: DentalEngineConfig, start_date: date) -> None:
        self.cfg = cfg
        self.start = start_date
        self.holidays = holiday_dates(cfg, start_date)
        self.region_ids = {r.key: region_id(i) for i, r in enumerate(cfg.organization.regions)}
        self.facility_ids = {
            f.key: facility_id(i) for i, f in enumerate(cfg.organization.facilities)
        }
        self.facilities = {f.key: f for f in cfg.organization.facilities}
        lead = timedelta(days=cfg.organization.announce_days_before_open)
        self.announce_on = {f.key: f.opening_date - lead for f in cfg.organization.facilities}

    # -- helpers -------------------------------------------------------------

    @staticmethod
    def _meta(ctx: Ctx) -> dict[str, Any]:
        meta: dict[str, Any] = ctx.state.meta.setdefault(ORG, {})
        meta.setdefault("created_us", {})
        meta.setdefault("assignments", {})
        meta.setdefault("budget_years", [])
        meta.setdefault("hours_ids", {})
        return meta

    @staticmethod
    def _instant(ctx: Ctx, day: date, hour: int) -> datetime:
        return ctx.local_dt(day, time(hour, 0))

    def _known_facilities(self, ctx: Ctx) -> list[Facility]:
        created = self._meta(ctx)["created_us"]
        return [f for f in self.cfg.organization.facilities if self.facility_ids[f.key] in created]

    # -- day 0 ---------------------------------------------------------------

    def init(self, ctx: Ctx) -> None:
        """Day-0 batch: reference sets, locations already announced, current budgets."""
        day0 = ctx.day
        self._emit_reference(ctx)
        for fac in self.cfg.organization.facilities:
            if self.announce_on[fac.key] <= day0:
                self._announce(ctx, fac, day0)
        for change in self.cfg.organization.region_changes:
            announce = change.effective - timedelta(days=change.announce_days_before)
            if announce <= day0:
                self._reassign(ctx, change.facility, change.to_region, change.effective, day0)
        year = self.start.year
        while budget_publish_date(self.cfg, year) <= day0:
            self._publish_budget(ctx, year, day0)
            year += 1
        if not self._meta(ctx)["budget_years"]:
            # The start year's budget predates the history; deliver it on day 0.
            self._publish_budget(ctx, self.start.year, day0)

    def _emit_reference(self, ctx: Ctx) -> None:
        """Reference classes: full image on day 0 (no source timestamps)."""
        cfg = self.cfg
        for i, region in enumerate(cfg.organization.regions):
            ctx.emit("region", {"region_id": region_id(i), "name": region.name})

        years = range(self.start.year, self.start.year + cfg.organization.holiday_years_ahead + 1)
        for year in years:
            for day, name in holidays_for_year(year, cfg.organization.holidays):
                ctx.emit(
                    "holiday_calendar",
                    {
                        "holiday_calendar_id": _alloc(ctx, "holiday_calendar").next_id(),
                        "holiday_date": day,
                        "name": name,
                    },
                )

        codes_to_id: dict[str, str] = {}
        for i, proc in enumerate(cfg.procedures):
            pid = procedure_id(i)
            codes_to_id[proc.code] = pid
            ctx.emit(
                "procedure",
                {
                    "procedure_id": pid,
                    "procedure_code": proc.code,
                    "name": proc.name,
                    "category": proc.category,
                    "standard_minutes": proc.minutes,
                    "list_fee_cents": proc.fee,
                },
            )
            for role in proc.roles:
                ctx.emit(
                    "procedure_role_eligibility",
                    {
                        "procedure_role_eligibility_id": _alloc(
                            ctx, "procedure_role_eligibility"
                        ).next_id(),
                        "procedure_id": pid,
                        "provider_role": role,
                    },
                )

        for code, description, terminal in APPOINTMENT_STATUS_CODES:
            ctx.emit(
                "appointment_status",
                {
                    "appointment_status_id": _alloc(ctx, "appointment_status").next_id(),
                    "status_code": code,
                    "description": description,
                    "is_terminal": terminal,
                },
            )

        for j, payer in enumerate(cfg.payers):
            pay_id = payer_id(j)
            ctx.emit(
                "payer",
                {
                    "payer_id": pay_id,
                    "name": payer.name,
                    "financial_class": payer.financial_class,
                },
            )
            excluded = set(payer.not_covered)
            for proc in cfg.procedures:
                covered = proc.code not in excluded
                ctx.emit(
                    "fee_schedule",
                    {
                        "fee_schedule_id": _alloc(ctx, "fee_schedule").next_id(),
                        "payer_id": pay_id,
                        "procedure_id": codes_to_id[proc.code],
                        "is_covered": covered,
                        "allowed_amount_cents": round(proc.fee * payer.fee_factor)
                        if covered
                        else 0,
                        "effective_from": cfg.fee_schedule_effective_from,
                        "effective_to": None,
                    },
                )

    # -- daily hook ----------------------------------------------------------

    def on_day_start(self, ctx: Ctx) -> None:
        day = ctx.day
        for fac in self.cfg.organization.facilities:
            if self.announce_on[fac.key] == day:
                self._announce(ctx, fac, day)
            elif (
                fac.opening_date == day
                and ctx.lifecycle_current("facility", self.facility_ids[fac.key]) == "planned"
            ):
                self._open(ctx, fac, day)
        for change in self.cfg.organization.region_changes:
            announce = change.effective - timedelta(days=change.announce_days_before)
            if announce == day:
                self._reassign(ctx, change.facility, change.to_region, change.effective, day)
        if budget_publish_date(self.cfg, day.year + 1) == day:
            self._publish_budget(ctx, day.year + 1, day)

    # -- facility lifecycle --------------------------------------------------

    def _facility_row(self, fac: Facility, status: str) -> dict[str, Any]:
        return {
            "facility_id": self.facility_ids[fac.key],
            "name": fac.name,
            "facility_type": "dental_clinic",
            "city": fac.city,
            "state": self.cfg.organization.state,
            "timezone": self.cfg.home_timezone,
            "operatory_count": fac.operatories,
            "opening_date": fac.opening_date,
            "status": status,
        }

    def _announce(self, ctx: Ctx, fac: Facility, day: date) -> None:
        meta = self._meta(ctx)
        fid = self.facility_ids[fac.key]
        at = self._instant(ctx, day, MASTER_DATA_HOUR)
        meta["created_us"][fid] = int(at.timestamp() * 1_000_000)
        ctx.track("facility", fid)
        status = "planned"
        if fac.opening_date <= day:
            ctx.transition("facility", fid, "open")
            status = "open"
        ctx.emit(
            "facility",
            {
                **self._facility_row(fac, status),
                "_op": "I",
                "source_created_at": at,
                "source_updated_at": at,
            },
        )
        for row in self.cfg.organization.hours_profiles[fac.hours]:
            hours_id = _alloc(ctx, "facility_hours").next_id()
            meta["hours_ids"][f"{fid}:{row.weekday}"] = hours_id
            ctx.emit(
                "facility_hours",
                {
                    "facility_hours_id": hours_id,
                    "facility_id": fid,
                    "weekday": row.weekday,
                    "open_time": row.open,
                    "close_time": row.close,
                    "_op": "I",
                    "source_created_at": at,
                    "source_updated_at": at,
                },
            )
        # Initial region assignment starts at opening (or is already current).
        self._assign(ctx, fid, self.region_ids[fac.region], fac.opening_date, at)
        # A location announced after its opening year's budget is published is
        # added to that budget (and any later published one) as an amendment.
        for year in meta["budget_years"]:
            self._emit_targets(ctx, fac, int(year), at, version=f"FY{year}-v1.1")

    def _open(self, ctx: Ctx, fac: Facility, day: date) -> None:
        fid = self.facility_ids[fac.key]
        ctx.transition("facility", fid, "open")
        at = self._instant(ctx, day, MASTER_DATA_HOUR)
        created = self._meta(ctx)["created_us"][fid]
        ctx.emit(
            "facility",
            {
                **self._facility_row(fac, "open"),
                "_op": "U",
                "source_created_at": datetime.fromtimestamp(created / 1_000_000, tz=UTC),
                "source_updated_at": at,
            },
        )

    # -- region assignments (SCD2 at the source) -----------------------------

    def _assign(self, ctx: Ctx, fid: str, rid: str, effective_from: date, at: datetime) -> None:
        assignment_id = _alloc(ctx, "facility_region_assignment").next_id()
        at_us = int(at.timestamp() * 1_000_000)
        self._meta(ctx)["assignments"][fid] = {
            "facility_region_assignment_id": assignment_id,
            "region_id": rid,
            "effective_from": effective_from.isoformat(),
            "created_us": at_us,
        }
        ctx.emit(
            "facility_region_assignment",
            {
                "facility_region_assignment_id": assignment_id,
                "facility_id": fid,
                "region_id": rid,
                "effective_from": effective_from,
                "effective_to": None,
                "_op": "I",
                "source_created_at": at,
                "source_updated_at": at,
            },
        )

    def _reassign(
        self, ctx: Ctx, facility_key: str, to_region: str, effective: date, day: date
    ) -> None:
        fid = self.facility_ids[facility_key]
        current = self._meta(ctx)["assignments"].get(fid)
        if current is None:
            raise ValueError(f"region change for {facility_key} before the location exists")
        at = self._instant(ctx, day, MASTER_DATA_HOUR)
        ctx.emit(
            "facility_region_assignment",
            {
                "facility_region_assignment_id": current["facility_region_assignment_id"],
                "facility_id": fid,
                "region_id": current["region_id"],
                "effective_from": date.fromisoformat(current["effective_from"]),
                "effective_to": effective - timedelta(days=1),
                "_op": "U",
                "source_created_at": datetime.fromtimestamp(
                    current["created_us"] / 1_000_000, tz=UTC
                ),
                "source_updated_at": at,
            },
        )
        self._assign(ctx, fid, self.region_ids[to_region], effective, at)

    # -- budgets -------------------------------------------------------------

    def _publish_budget(self, ctx: Ctx, year: int, day: date) -> None:
        meta = self._meta(ctx)
        if year in meta["budget_years"]:
            return
        meta["budget_years"].append(year)
        at = self._instant(ctx, day, self.cfg.targets.publish_hour_local)
        for fac in self._known_facilities(ctx):
            self._emit_targets(ctx, fac, year, at, version=f"FY{year}-v1")

    def _emit_targets(
        self, ctx: Ctx, fac: Facility, year: int, at: datetime, *, version: str
    ) -> None:
        fid = self.facility_ids[fac.key]
        first_month = 1
        if year == self.start.year:
            first_month = self.start.month  # no targets for months before the history
        for month in range(first_month, 13):
            if date(year, month, calendar.monthrange(year, month)[1]) < fac.opening_date:
                continue
            gen = ctx.keyed("do.target_noise", fid, year, month)
            noise = max(0.5, 1.0 + float(gen.normal(0.0, self.cfg.targets.facility_noise_sd)))
            values = target_values(
                self.cfg,
                fac,
                year,
                month,
                start_year=self.start.year,
                holidays=self.holidays,
                noise=noise,
            )
            for metric in METRIC_CODE_DOMAIN:
                ctx.emit(
                    "location_target",
                    {
                        "location_target_id": _alloc(ctx, "location_target").next_id(),
                        "facility_id": fid,
                        "metric_code": metric,
                        "period_start": date(year, month, 1),
                        "target_value": int(values[metric]),
                        "unit": METRIC_UNITS[metric],
                        "budget_version": version,
                        "_op": "I",
                        "source_created_at": at,
                        "source_updated_at": at,
                    },
                )
