"""Providers, weekly schedules, published availability, time off and turnover (M2).

Capacity is modelled the way a practice-management system exposes it:

- ``schedule_template``: each provider's recurring weekly pattern (which
  location, which hours) — the *planned* capacity.
- ``provider_availability``: concrete clinical and break intervals published
  on a rolling horizon — the *bookable* capacity. Fill rate and utilization
  use these intervals as their denominator.
- Time off and sick calls cancel published intervals (status ``cancelled``
  with a reason), and departures cancel everything after the last day, so the
  gap between planned and bookable capacity is measurable.

Turnover creates vacancies: a resignation is recorded with notice, the
replacement starts after a configurable gap, and new locations open with
lean staffing that fills in a few months later.

State lives in ``SimState.meta[WF]`` and is JSON-native (ADR-004): dates as ISO
strings, instants as epoch microseconds. Availability is kept only for today
and later (it is pruned daily) so the store stays bounded.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import numpy as np

from common.engine.clock import US, to_us
from common.engine.engine import Ctx
from common.generators.person import PersonGenerator
from common.simulation.rng import RNGManager
from common.utilities.ids import IdAllocator

from ..catalog import CREDENTIALS, ID_PREFIXES
from ..config.models import DentalEngineConfig, Facility
from .org import OrgFlows
from .scenarios import sick_rate_multiplier, turnover_multiplier

WF = "wf"
BOOKABLE_ROLES = ("dentist", "hygienist")
ROLE_ORDER = ("dentist", "hygienist", "dental_assistant")

# Local wall-clock hours at which the source systems record each kind of change.
HOUR_START = 7
HOUR_HIRE = 9
HOUR_TIME_OFF = 10
HOUR_RESIGN = 11
SICK_CALL = time(6, 15)


def _rhu(x: float) -> int:
    """Round half up (Python's round() is half-to-even)."""
    return int(x + 0.5)


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _dt(us: int) -> datetime:
    return datetime.fromtimestamp(us / US, tz=UTC)


def _d(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def role_counts(cfg: DentalEngineConfig, operatories: int) -> dict[str, int]:
    """Steady-state headcount per role for a location."""
    wf = cfg.workforce
    dentists = max(1, _rhu(operatories * wf.per_operatory["dentist"]))
    return {
        "dentist": dentists,
        "hygienist": max(1, _rhu(operatories * wf.per_operatory["hygienist"])),
        "dental_assistant": max(1, _rhu(dentists * wf.assistants_per_dentist)),
    }


class WorkforceFlows:
    """Emits provider master data, schedules, availability and time off."""

    def __init__(self, cfg: DentalEngineConfig, org: OrgFlows, rng: RNGManager) -> None:
        self.cfg = cfg
        self.wf = cfg.workforce
        self.org = org
        self.people = PersonGenerator(
            rng.keyed("do.person.pools"), cfg.demographics, rng.derive_seed("do.faker.pools")
        )
        #: Called as listener(ctx, provider_id, work_date, at) after published
        #: time for that provider-day is cancelled (scheduling rebooks).
        self.cancel_listeners: list[Callable[[Ctx, str, date, datetime], None]] = []
        self._bookable_cache: tuple[date | None, dict[tuple[str, str, str], Any]] = (None, {})
        self.hours: dict[str, dict[int, tuple[int, int]]] = {
            name: {r.weekday: (_minutes(r.open), _minutes(r.close)) for r in rows}
            for name, rows in cfg.organization.hours_profiles.items()
        }

    # -- state ---------------------------------------------------------------

    @staticmethod
    def meta(ctx: Ctx) -> dict[str, Any]:
        meta: dict[str, Any] = ctx.state.meta.setdefault(WF, {})
        for key in ("providers", "templates", "assignments", "time_off", "avail", "by_day"):
            meta.setdefault(key, {})
        meta.setdefault("offers", [])
        meta.setdefault("offer_seq", 0)
        return meta

    def _at(self, ctx: Ctx, day: date, hour: int, minute: int = 0) -> datetime:
        return ctx.local_dt(day, time(hour, minute))

    def _alloc(self, ctx: Ctx, entity: str) -> str:
        return IdAllocator(ctx.state.counters, entity, ID_PREFIXES[entity]).next_id()

    # -- day 0 ---------------------------------------------------------------

    def init(self, ctx: Ctx) -> None:
        day0 = ctx.day
        for fac in self.cfg.organization.facilities:
            if self.org.announce_on[fac.key] > day0:
                continue
            if fac.opening_date <= day0:
                self._initial_roster(ctx, fac, day0)
            else:
                self._schedule_new_location(ctx, fac, day0)
        self._process_offers(ctx, day0)
        horizon = self.wf.availability_horizon_days
        for offset in range(1, horizon + 1):
            self._publish_day(ctx, day0 + timedelta(days=offset), day0)

    def _initial_roster(self, ctx: Ctx, fac: Facility, day0: date) -> None:
        """Staff already employed on day 0, with hire dates in the past."""
        earliest = max(
            fac.opening_date - timedelta(days=self.wf.new_location.hire_lead_days),
            day0 - timedelta(days=365 * self.wf.initial_tenure_years_max),
        )
        latest = max(earliest, day0 - timedelta(days=30))
        fid = self.org.facility_ids[fac.key]
        for role in ROLE_ORDER:
            for n in range(role_counts(self.cfg, fac.operatories)[role]):
                gen = ctx.keyed("do.roster", fid, role, n)
                span = (latest - earliest).days
                hire = earliest + timedelta(days=int(gen.integers(0, span + 1)))
                emp = self._employment_type(gen, role)
                created = self._at(ctx, hire, HOUR_HIRE)
                pid = self._create_provider(ctx, fac, role, emp, hire, gen, created)
                ctx.transition("provider", pid, "active")
                self.meta(ctx)["providers"][pid]["status"] = "active"
                self._emit_provider(ctx, pid, created, created)

    def _employment_type(self, gen: np.random.Generator, role: str) -> str:
        return "part_time" if gen.random() < self.wf.part_time_share[role] else "full_time"

    # -- daily hook ----------------------------------------------------------

    def on_day_start(self, ctx: Ctx) -> None:
        day = ctx.day
        meta = self.meta(ctx)
        for fac in self.cfg.organization.facilities:
            if self.org.announce_on[fac.key] == day:
                self._schedule_new_location(ctx, fac, day)
        self._process_offers(ctx, day)
        for pid in sorted(meta["providers"]):
            p = meta["providers"][pid]
            if p["status"] == "hired" and p["hire"] == day.isoformat():
                self._set_status(ctx, pid, "active", self._at(ctx, day, HOUR_START))
            elif p["status"] == "active" and p["term"] and _d(p["term"]) == day - timedelta(1):
                self._set_status(ctx, pid, "terminated", self._at(ctx, day, HOUR_HIRE))
        self._resignations(ctx, day)
        self._planned_time_off(ctx, day)
        self._sick_calls(ctx, day)
        self._publish_day(ctx, day + timedelta(days=self.wf.availability_horizon_days), day)
        self._prune(ctx, day)

    # -- hiring --------------------------------------------------------------

    def _queue_offer(
        self, ctx: Ctx, fac_key: str, role: str, emp: str | None, hire_on: date, offer_on: date
    ) -> None:
        meta = self.meta(ctx)
        meta["offer_seq"] += 1
        meta["offers"].append(
            {
                "seq": meta["offer_seq"],
                "facility": fac_key,
                "role": role,
                "emp": emp,
                "hire_on": hire_on.isoformat(),
                "offer_on": offer_on.isoformat(),
            }
        )

    def _schedule_new_location(self, ctx: Ctx, fac: Facility, day: date) -> None:
        """A new location opens lean and fills its remaining positions later."""
        nl = self.wf.new_location
        first_start = fac.opening_date - timedelta(days=nl.hire_lead_days)
        second_start = fac.opening_date + timedelta(days=30 * nl.full_staffing_month)
        for role in ROLE_ORDER:
            total = role_counts(self.cfg, fac.operatories)[role]
            initial = max(1, _rhu(total * nl.initial_staffing_share))
            for n in range(total):
                start = first_start if n < initial else second_start
                offer = max(day, start - timedelta(days=self.wf.offer_lead_days))
                self._queue_offer(ctx, fac.key, role, None, start, offer)

    def _process_offers(self, ctx: Ctx, day: date) -> None:
        meta = self.meta(ctx)
        due = [o for o in meta["offers"] if _d(o["offer_on"]) <= day]  # type: ignore[operator]
        meta["offers"] = [o for o in meta["offers"] if o not in due]
        for offer in sorted(due, key=lambda o: o["seq"]):
            fac = self.org.facilities[offer["facility"]]
            gen = ctx.keyed("do.hire", offer["seq"])
            emp = offer["emp"] or self._employment_type(gen, offer["role"])
            created = self._at(ctx, day, HOUR_HIRE)
            pid = self._create_provider(
                ctx, fac, offer["role"], emp, date.fromisoformat(offer["hire_on"]), gen, created
            )
            self._emit_provider(ctx, pid, created, created)

    def _create_provider(
        self,
        ctx: Ctx,
        fac: Facility,
        role: str,
        emp: str,
        hire: date,
        gen: np.random.Generator,
        created: datetime,
    ) -> str:
        """Register a provider, their location assignments and weekly template."""
        meta = self.meta(ctx)
        pid = self._alloc(ctx, "provider")
        ctx.track("provider", pid)
        sex = "F" if gen.random() < self.cfg.demographics.sex.get("F", 0.5) else "M"
        firsts = self.people._first_female if sex == "F" else self.people._first_male
        first = str(firsts[int(gen.integers(len(firsts)))])
        last = str(self.people._last[int(gen.integers(len(self.people._last)))])
        creds = CREDENTIALS[role]
        meta["providers"][pid] = {
            "role": role,
            "emp": emp,
            "facility": fac.key,
            "first": first,
            "last": last,
            "credential": creds[int(gen.integers(len(creds)))],
            "hire": hire.isoformat(),
            "term": None,
            "status": "hired",
            "created_us": to_us(created),
        }
        days = self._pattern_days(gen, fac, emp)
        secondary = self._float_partner(gen, fac, role, hire)
        facility_by_day: dict[int, Facility] = {}
        for i, weekday in enumerate(days):
            use_second = (
                secondary is not None and i % 2 == 1 and weekday in self.hours[secondary.hours]
            )
            facility_by_day[weekday] = secondary if use_second and secondary else fac
        late = bool(gen.random() < 0.5)
        meta["assignments"][pid] = []
        assigned = [fac] + ([secondary] if secondary in facility_by_day.values() else [])
        for f in assigned:
            assert f is not None
            meta["assignments"][pid].append(
                {
                    "id": self._alloc(ctx, "provider_facility_assignment"),
                    "facility_id": self.org.facility_ids[f.key],
                    "is_primary": f.key == fac.key,
                    "eff_from": hire.isoformat(),
                    "eff_to": None,
                    "created_us": to_us(created),
                }
            )
        meta["templates"][pid] = []
        for weekday in sorted(facility_by_day):
            f = facility_by_day[weekday]
            start, end = self._shift(f, weekday, late)
            break_start, break_min = self._break(start, end)
            meta["templates"][pid].append(
                {
                    "id": self._alloc(ctx, "schedule_template"),
                    "facility_id": self.org.facility_ids[f.key],
                    "facility": f.key,
                    "weekday": weekday,
                    "start": _hhmm(start),
                    "end": _hhmm(end),
                    "break_start": _hhmm(break_start) if break_start is not None else None,
                    "break_min": break_min,
                    "eff_from": hire.isoformat(),
                    "eff_to": None,
                    "created_us": to_us(created),
                }
            )
        for row in meta["assignments"][pid]:
            self._emit_assignment(ctx, pid, row, created)
        for row in meta["templates"][pid]:
            self._emit_template(ctx, pid, row, created)
        return pid

    def _pattern_days(self, gen: np.random.Generator, fac: Facility, emp: str) -> list[int]:
        open_days = [d for d in sorted(self.hours[fac.hours]) if self.wf.weekday_weights[d] > 0]
        k = min(self.wf.days_per_week[emp], len(open_days))
        weights = np.array([self.wf.weekday_weights[d] for d in open_days], dtype=float)
        picked = gen.choice(open_days, size=k, replace=False, p=weights / weights.sum())
        return sorted(int(d) for d in picked)

    def _float_partner(
        self, gen: np.random.Generator, fac: Facility, role: str, hire: date
    ) -> Facility | None:
        if role != "dentist" or gen.random() >= self.wf.float_share_dentist:
            return None
        partners = [
            f
            for f in self.cfg.organization.facilities
            if f.region == fac.region and f.key != fac.key and f.opening_date <= hire
        ]
        if not partners:
            return None
        return partners[int(gen.integers(len(partners)))]

    def _shift(self, fac: Facility, weekday: int, late: bool) -> tuple[int, int]:
        open_, close = self.hours[fac.hours][weekday]
        longest = int(self.wf.max_shift_hours * 60)
        if close - open_ <= longest:
            return open_, close
        return (close - longest, close) if late else (open_, open_ + longest)

    def _break(self, start: int, end: int) -> tuple[int | None, int]:
        length = end - start
        if self.wf.break_minutes <= 0 or length < self.wf.break_min_shift_hours * 60:
            return None, 0
        mid = start + (length - self.wf.break_minutes) // 2
        return mid - mid % 30, self.wf.break_minutes

    # -- emitters ------------------------------------------------------------

    def _emit_provider(
        self, ctx: Ctx, pid: str, created: datetime, updated: datetime, op: str = "I"
    ) -> None:
        p = self.meta(ctx)["providers"][pid]
        ctx.emit(
            "provider",
            {
                "provider_id": pid,
                "first_name": p["first"],
                "last_name": p["last"],
                "provider_role": p["role"],
                "credential": p["credential"],
                "employment_type": p["emp"],
                "hire_date": date.fromisoformat(p["hire"]),
                "termination_date": _d(p["term"]),
                "status": p["status"],
                "_op": op,
                "source_created_at": created,
                "source_updated_at": updated,
            },
        )

    def _emit_assignment(
        self, ctx: Ctx, pid: str, row: dict[str, Any], updated: datetime, op: str = "I"
    ) -> None:
        ctx.emit(
            "provider_facility_assignment",
            {
                "provider_facility_assignment_id": row["id"],
                "provider_id": pid,
                "facility_id": row["facility_id"],
                "is_primary": row["is_primary"],
                "effective_from": date.fromisoformat(row["eff_from"]),
                "effective_to": _d(row["eff_to"]),
                "_op": op,
                "source_created_at": _dt(row["created_us"]),
                "source_updated_at": updated,
            },
        )

    def _emit_template(
        self, ctx: Ctx, pid: str, row: dict[str, Any], updated: datetime, op: str = "I"
    ) -> None:
        ctx.emit(
            "schedule_template",
            {
                "schedule_template_id": row["id"],
                "provider_id": pid,
                "facility_id": row["facility_id"],
                "weekday": row["weekday"],
                "start_time": row["start"],
                "end_time": row["end"],
                "break_start_time": row["break_start"],
                "break_minutes": row["break_min"],
                "effective_from": date.fromisoformat(row["eff_from"]),
                "effective_to": _d(row["eff_to"]),
                "_op": op,
                "source_created_at": _dt(row["created_us"]),
                "source_updated_at": updated,
            },
        )

    def _emit_availability(
        self, ctx: Ctx, avail_id: str, row: dict[str, Any], updated: datetime, op: str
    ) -> None:
        ctx.emit(
            "provider_availability",
            {
                "provider_availability_id": avail_id,
                "provider_id": row["pid"],
                "facility_id": row["fid"],
                "work_date": date.fromisoformat(row["date"]),
                "start_at": _dt(row["start_us"]),
                "end_at": _dt(row["end_us"]),
                "availability_type": row["type"],
                "is_bookable": row["bookable"],
                "status": row["status"],
                "cancel_reason": row.get("reason"),
                "_op": op,
                "source_created_at": _dt(row["created_us"]),
                "source_updated_at": updated,
            },
        )

    # -- status changes ------------------------------------------------------

    def _set_status(self, ctx: Ctx, pid: str, status: str, at: datetime) -> None:
        p = self.meta(ctx)["providers"][pid]
        ctx.transition("provider", pid, status)
        p["status"] = status
        self._emit_provider(ctx, pid, _dt(p["created_us"]), at, op="U")

    def _resignations(self, ctx: Ctx, day: date) -> None:
        meta = self.meta(ctx)
        for pid in sorted(meta["providers"]):
            p = meta["providers"][pid]
            if p["status"] != "active" or p["term"]:
                continue
            fid = self.org.facility_ids[p["facility"]]
            rate = (self.wf.annual_turnover[p["role"]] / 365.0) * turnover_multiplier(
                ctx, self.org, fid
            )
            gen = ctx.keyed("do.resign", pid, day.toordinal())
            if gen.random() >= rate:
                continue
            term = day + timedelta(days=self.wf.resignation_notice_days)
            at = self._at(ctx, day, HOUR_RESIGN)
            p["term"] = term.isoformat()
            self._emit_provider(ctx, pid, _dt(p["created_us"]), at, op="U")
            for row in meta["assignments"][pid]:
                row["eff_to"] = term.isoformat()
                self._emit_assignment(ctx, pid, row, at, op="U")
            for row in meta["templates"][pid]:
                row["eff_to"] = term.isoformat()
                self._emit_template(ctx, pid, row, at, op="U")
            self._cancel(ctx, pid, term + timedelta(days=1), None, "separation", at)
            lo, hi = self.wf.vacancy_days[p["role"]]
            hire_on = term + timedelta(days=1 + int(gen.integers(lo, hi + 1)))
            offer_on = max(day + timedelta(days=1), hire_on - timedelta(self.wf.offer_lead_days))
            self._queue_offer(ctx, p["facility"], p["role"], p["emp"], hire_on, offer_on)

    # -- time off ------------------------------------------------------------

    def _overlaps(self, ctx: Ctx, pid: str, start: date, end: date) -> bool:
        for s, e, _kind in self.meta(ctx)["time_off"].get(pid, []):
            if not (end < date.fromisoformat(s) or start > date.fromisoformat(e)):
                return True
        return False

    def _record_time_off(
        self, ctx: Ctx, pid: str, kind: str, start: date, end: date, planned: bool, at: datetime
    ) -> None:
        self.meta(ctx)["time_off"].setdefault(pid, []).append(
            [start.isoformat(), end.isoformat(), kind]
        )
        ctx.emit(
            "time_off",
            {
                "time_off_id": self._alloc(ctx, "time_off"),
                "provider_id": pid,
                "kind": kind,
                "start_date": start,
                "end_date": end,
                "is_planned": planned,
                "occurred_at": at,
                "recorded_at": at,
            },
        )
        self._cancel(ctx, pid, start, end, kind, at)

    def _planned_time_off(self, ctx: Ctx, day: date) -> None:
        meta = self.meta(ctx)
        t = self.wf.time_off
        mean_block = (t.vacation_block_days[0] + t.vacation_block_days[1]) / 2
        kinds = (
            (
                "vacation",
                t.vacation_days_per_year / mean_block,
                t.vacation_lead_days,
                t.vacation_block_days,
            ),
            ("training", t.training_days_per_year, t.training_lead_days, (1, 1)),
        )
        for pid in sorted(meta["providers"]):
            p = meta["providers"][pid]
            if p["status"] == "terminated":
                continue
            for kind, per_year, (lead_lo, lead_hi), (len_lo, len_hi) in kinds:
                gen = ctx.keyed("do.time_off", kind, pid, day.toordinal())
                if gen.random() >= per_year / 365.0:
                    continue
                start = day + timedelta(days=int(gen.integers(lead_lo, lead_hi + 1)))
                end = start + timedelta(days=int(gen.integers(len_lo, len_hi + 1)) - 1)
                term = _d(p["term"])
                if (term and start > term) or self._overlaps(ctx, pid, start, end):
                    continue
                self._record_time_off(
                    ctx, pid, kind, start, end, True, self._at(ctx, day, HOUR_TIME_OFF)
                )

    def _sick_calls(self, ctx: Ctx, day: date) -> None:
        meta = self.meta(ctx)
        t = self.wf.time_off
        rate = t.sick_days_per_year / t.working_days_per_year
        at = ctx.local_dt(day, SICK_CALL)
        working = sorted(
            {
                row["pid"]
                for row in meta["avail"].values()
                if row["date"] == day.isoformat() and row["status"] == "published"
            }
        )
        for pid in working:
            fid = self.org.facility_ids[meta["providers"][pid]["facility"]]
            p_sick = rate * sick_rate_multiplier(ctx, self.org, fid)
            if ctx.keyed("do.sick", pid, day.toordinal()).random() < p_sick:
                self._record_time_off(ctx, pid, "sick", day, day, False, at)

    # -- availability --------------------------------------------------------

    def _cancel(
        self, ctx: Ctx, pid: str, start: date, end: date | None, reason: str, at: datetime
    ) -> None:
        """Cancel published intervals for a provider in [start, end] (open-ended if None)."""
        meta = self.meta(ctx)
        horizon_end = ctx.day + timedelta(days=self.wf.availability_horizon_days)
        last = min(end, horizon_end) if end else horizon_end
        day = max(start, ctx.day)
        while day <= last:
            changed = False
            for avail_id in meta["by_day"].get(f"{pid}|{day.isoformat()}", []):
                row = meta["avail"][avail_id]
                if row["status"] != "published":
                    continue
                row["status"] = "cancelled"
                row["reason"] = reason
                self._emit_availability(ctx, avail_id, row, at, op="U")
                changed = True
            if changed:
                self._bookable_cache = (None, {})
                for listener in self.cancel_listeners:
                    listener(ctx, pid, day, at)
            day += timedelta(days=1)

    def works_on(self, ctx: Ctx, pid: str, day: date) -> dict[str, Any] | None:
        """The template row that schedules ``pid`` on ``day``, if they work then."""
        meta = self.meta(ctx)
        p = meta["providers"][pid]
        if p["role"] not in BOOKABLE_ROLES or date.fromisoformat(p["hire"]) > day:
            return None
        term = _d(p["term"])
        if term and day > term:
            return None
        if day in self.org.holidays:
            return None
        for row in meta["templates"][pid]:
            if row["weekday"] != day.weekday():
                continue
            eff_to = _d(row["eff_to"])
            if date.fromisoformat(row["eff_from"]) > day or (eff_to and day > eff_to):
                continue
            if self.org.facilities[row["facility"]].opening_date > day:
                return None
            for s, e, _kind in meta["time_off"].get(pid, []):
                if date.fromisoformat(s) <= day <= date.fromisoformat(e):
                    return None
            template: dict[str, Any] = row
            return template
        return None

    def bookable_intervals(
        self, ctx: Ctx, facility_id: str, day: date, role: str
    ) -> list[tuple[str, int, int]]:
        """Published clinical intervals (provider, start_us, end_us) for a role at a location.

        Cached for the current simulated day; any cancellation clears the cache.
        """
        cache_day, cache = self._bookable_cache
        if cache_day != ctx.day:
            cache = {}
            self._bookable_cache = (ctx.day, cache)
        key = (facility_id, day.isoformat(), role)
        if key not in cache:
            meta = self.meta(ctx)
            out: list[tuple[str, int, int]] = []
            for pid in sorted(meta["providers"]):
                if meta["providers"][pid]["role"] != role:
                    continue
                for avail_id in meta["by_day"].get(f"{pid}|{day.isoformat()}", []):
                    row = meta["avail"][avail_id]
                    if (
                        row["fid"] == facility_id
                        and row["bookable"]
                        and row["status"] == "published"
                    ):
                        out.append((pid, row["start_us"], row["end_us"]))
            cache[key] = out
        result: list[tuple[str, int, int]] = cache[key]
        return result

    def _publish_day(self, ctx: Ctx, day: date, publish_day: date) -> None:
        self._bookable_cache = (None, {})
        meta = self.meta(ctx)
        created = self._at(ctx, publish_day, self.wf.publish_hour_local)
        for pid in sorted(meta["providers"]):
            row = self.works_on(ctx, pid, day)
            if row is None:
                continue
            start = _minutes(row["start"])
            end = _minutes(row["end"])
            pieces: list[tuple[int, int, str]] = []
            if row["break_start"]:
                b0 = _minutes(row["break_start"])
                b1 = b0 + row["break_min"]
                pieces = [(start, b0, "clinical"), (b0, b1, "break"), (b1, end, "clinical")]
            else:
                pieces = [(start, end, "clinical")]
            ids: list[str] = []
            for a, b, kind in pieces:
                avail_id = self._alloc(ctx, "provider_availability")
                record = {
                    "pid": pid,
                    "fid": row["facility_id"],
                    "date": day.isoformat(),
                    "start_us": to_us(ctx.local_dt(day, time(a // 60, a % 60))),
                    "end_us": to_us(ctx.local_dt(day, time(b // 60, b % 60))),
                    "type": kind,
                    "bookable": kind == "clinical",
                    "status": "published",
                    "created_us": to_us(created),
                }
                meta["avail"][avail_id] = record
                ids.append(avail_id)
                self._emit_availability(ctx, avail_id, record, created, op="I")
            meta["by_day"][f"{pid}|{day.isoformat()}"] = ids

    def _prune(self, ctx: Ctx, day: date) -> None:
        """Drop availability before today (no later change can touch it)."""
        meta = self.meta(ctx)
        cutoff = day.isoformat()
        stale = [k for k, row in meta["avail"].items() if row["date"] < cutoff]
        for key in stale:
            del meta["avail"][key]
        for key in [k for k in meta["by_day"] if k.split("|")[1] < cutoff]:
            del meta["by_day"][key]
