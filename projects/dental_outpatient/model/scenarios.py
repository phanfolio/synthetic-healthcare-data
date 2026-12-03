"""Scenario overlays for the dental outpatient project (M5).

Two scenario kinds (validated by ``DentalScenarioKind``):

- ``regional_performance_decline``: stable appointment request demand, while
  targeted facilities experience higher no-shows, lower booking-to-completion
  conversion (higher patient cancellations / fewer reschedules), a shift away
  from high-fee major procedures, and elevated unplanned provider absences /
  turnover.
- ``reminder_policy_change``: improved confirmation outreach at targeted
  facilities reduces no-shows.

Active scenario windows emit ``latent/scenario_effect`` once per
``(scenario_name, facility_id)`` for validation without leaking into landing
tables.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from common.engine.engine import Ctx

from .org import OrgFlows

KIND_DECLINE = "regional_performance_decline"
KIND_REMINDER = "reminder_policy_change"

#: Procedure categories treated as high-fee "major" work.
HIGH_VALUE_CATEGORIES = {"prosthodontic", "implant", "endodontic"}
#: Mid-value categories that soften less aggressively under a decline.
MID_VALUE_CATEGORIES = {"restorative", "periodontic", "oral_surgery"}


def _fac_key(org: OrgFlows, facility_id: str) -> str | None:
    """The config key for ``facility_id`` (the reverse of ``facility_ids``)."""
    for key, fid in org.facility_ids.items():
        if fid == facility_id:
            return key
    return None


def _region_id(ctx: Ctx, org: OrgFlows, facility_id: str, fac_key: str) -> str:
    """The facility's current region id (SCD2 assignment, config fallback)."""
    assignments = ctx.state.meta.get("org", {}).get("assignments", {})
    rid = assignments.get(facility_id, {}).get("region_id")
    if rid:
        return str(rid)
    return org.region_ids[org.facilities[fac_key].region]


def facility_matches(ctx: Ctx, org: OrgFlows, facility_id: str, targets: dict[str, str]) -> bool:
    """Whether ``facility_id`` satisfies a scenario spec's ``targets``.

    An empty ``targets`` applies to every facility. ``"facility"`` targets are
    comma-separated facility keys or ids; ``"region"`` targets are
    comma-separated region keys (case-insensitive) matched against the current
    region id, the config region key, or the current region key.
    """
    fac_key = _fac_key(org, facility_id)
    if fac_key is None:
        return False
    if not targets:
        return True
    if "facility" in targets:
        tokens = {t.strip() for t in targets["facility"].split(",")}
        if facility_id not in tokens and fac_key not in tokens:
            return False
    if "region" in targets:
        tokens = {t.strip().lower() for t in targets["region"].split(",")}
        rid = _region_id(ctx, org, facility_id, fac_key)
        fac_region = org.facilities[fac_key].region
        current_key = next((k for k, v in org.region_ids.items() if v == rid), fac_region)
        if (
            rid.lower() not in tokens
            and fac_region.lower() not in tokens
            and current_key.lower() not in tokens
        ):
            return False
    return True


def active_specs_for_facility(
    ctx: Ctx, org: OrgFlows, facility_id: str, kind: str, day: date | None = None
) -> list[Any]:
    """Scenario specs of ``kind`` active at ``facility_id`` on ``day``."""
    if ctx.run is None:
        return []
    active_day = day or ctx.day
    specs: list[Any] = []
    for spec in ctx.run.scenarios:
        if (
            spec.kind == kind
            and spec.active_on(active_day)
            and facility_matches(ctx, org, facility_id, spec.targets)
        ):
            _log_latent_once(ctx, org, facility_id, spec)
            specs.append(spec)
    return specs


def _log_latent_once(ctx: Ctx, org: OrgFlows, facility_id: str, spec: Any) -> None:
    """Emit one ``latent/scenario_effect`` row per (scenario, facility)."""
    logged: list[str] = ctx.state.meta.setdefault("scen_logged", [])
    key = f"{spec.name}|{facility_id}"
    if key in logged:
        return
    logged.append(key)
    fac_key = _fac_key(org, facility_id)
    region_id = _region_id(ctx, org, facility_id, fac_key) if fac_key else None
    ctx.emit(
        "latent/scenario_effect",
        {
            "scenario": spec.name,
            "kind": spec.kind,
            "facility_id": facility_id,
            "facility_key": fac_key,
            "region_id": region_id,
            "window_start": spec.start,
            "window_end": spec.end,
            "magnitude": float(spec.magnitude),
        },
    )


# ---------------------------------------------------------------------------
# Modifiers. Every function returns the baseline value untouched when no
# scenario applies, and consumes ZERO extra RNG draws so baseline determinism
# is 100% preserved.


def turnover_multiplier(ctx: Ctx, org: OrgFlows, facility_id: str) -> float:
    mult = 1.0
    for spec in active_specs_for_facility(ctx, org, facility_id, KIND_DECLINE):
        mult *= 1.0 + 2.0 * float(spec.magnitude)
    return mult


def sick_rate_multiplier(ctx: Ctx, org: OrgFlows, facility_id: str) -> float:
    mult = 1.0
    for spec in active_specs_for_facility(ctx, org, facility_id, KIND_DECLINE):
        mult *= 1.0 + 2.5 * float(spec.magnitude)
    return mult


def cancel_rate_for(
    ctx: Ctx, org: OrgFlows, facility_id: str, base_rate: float, on_day: date | None = None
) -> float:
    rate = base_rate
    for spec in active_specs_for_facility(ctx, org, facility_id, KIND_DECLINE, day=on_day):
        rate *= 1.0 + 1.8 * float(spec.magnitude)
    return min(0.85, rate)


def reschedule_share_for(ctx: Ctx, org: OrgFlows, facility_id: str, base_share: float) -> float:
    share = base_share
    for spec in active_specs_for_facility(ctx, org, facility_id, KIND_DECLINE):
        share *= max(0.1, 1.0 - 0.8 * float(spec.magnitude))
    return share


def confirm_rate_for(ctx: Ctx, org: OrgFlows, facility_id: str, base_rate: float) -> float:
    rate = base_rate
    for spec in active_specs_for_facility(ctx, org, facility_id, KIND_DECLINE):
        rate *= max(0.2, 1.0 - 0.5 * float(spec.magnitude))
    for spec in active_specs_for_facility(ctx, org, facility_id, KIND_REMINDER):
        rate = min(0.98, rate + float(spec.magnitude) * (1.0 - rate))
    return min(0.98, max(0.0, rate))


def no_show_multiplier(
    ctx: Ctx, org: OrgFlows, facility_id: str, confirmed: bool, on_day: date | None = None
) -> float:
    mult = 1.0
    for spec in active_specs_for_facility(ctx, org, facility_id, KIND_DECLINE, day=on_day):
        mult *= 1.0 + 2.8 * float(spec.magnitude)
    for spec in active_specs_for_facility(ctx, org, facility_id, KIND_REMINDER, day=on_day):
        if confirmed:
            mult *= max(0.25, 1.0 - 0.9 * float(spec.magnitude))
        else:
            mult *= max(0.5, 1.0 - 0.4 * float(spec.magnitude))
    return mult


def finding_multiplier(ctx: Ctx, org: OrgFlows, facility_id: str, category: str) -> float:
    mult = 1.0
    for spec in active_specs_for_facility(ctx, org, facility_id, KIND_DECLINE):
        if category in HIGH_VALUE_CATEGORIES:
            mult *= max(0.15, 1.0 - 1.5 * float(spec.magnitude))
        elif category in MID_VALUE_CATEGORIES:
            mult *= max(0.4, 1.0 - 0.6 * float(spec.magnitude))
    return mult


def acceptance_multiplier(ctx: Ctx, org: OrgFlows, facility_id: str, category: str) -> float:
    mult = 1.0
    for spec in active_specs_for_facility(ctx, org, facility_id, KIND_DECLINE):
        if category in HIGH_VALUE_CATEGORIES:
            mult *= max(0.25, 1.0 - 1.2 * float(spec.magnitude))
        else:
            mult *= max(0.5, 1.0 - 0.5 * float(spec.magnitude))
    return mult
