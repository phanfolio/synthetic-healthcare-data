"""Hospital system project definition on the engine (PLAN M3)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from common.config.models import ProjectRunConfig
from common.engine.engine import Ctx, Emissions, Engine
from common.simulation.rng import RNGManager

from .catalog import HOSPITAL_CATALOG
from .model.core import Population, revive_state, sync_state
from .model.flows import HospitalFlows
from .model.lifecycles import MACHINES

PROJECT_ROOT = Path(__file__).resolve().parent


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """Recursive dict merge: the overlay wins leaf-by-leaf (ADR-014)."""
    out = dict(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _load_params(run_config: ProjectRunConfig) -> dict[str, Any]:
    """Model parameters: the run's ``model_config`` YAML overlaid by a
    ``calibrated.yaml`` sitting next to it, when present."""
    model_path = Path(run_config.model_yaml)
    if not model_path.is_absolute():
        model_path = Path(__file__).resolve().parents[2] / model_path
    params = yaml.safe_load(model_path.read_text()) or {}
    calibrated = model_path.parent / "calibrated.yaml"
    if calibrated.exists():
        overlay = yaml.safe_load(calibrated.read_text()) or {}
        params = _deep_merge(params, overlay)
    params["simulation"] = {"start_date": run_config.simulation.start_date.isoformat()}
    params["home_timezone"] = run_config.simulation.home_timezone
    return params


def build_engine(run_config: ProjectRunConfig) -> Engine:
    """Wire the hospital engine from the run config."""
    params = _load_params(run_config)
    # CO-3/M0-5 enforcement at engine build: unknown scenario kinds raise.
    from .config.models import HospitalScenarioKind

    for spec in run_config.scenarios:
        HospitalScenarioKind(spec.kind)
    engine = Engine(
        run_config.simulation.home_timezone,
        model_params=params,
        run=run_config,
    )
    for name, machine in MACHINES.items():
        engine.register_machine(name, machine)
    population = Population(params, RNGManager(run_config.seed))
    flows = HospitalFlows(params, population)

    engine.register("hs.triage_due", flows.on_triage_due)
    engine.register("hs.lwbs_check", flows.on_lwbs_check)
    engine.register("hs.ed_outcome_due", flows.on_ed_outcome_due)
    engine.register("hs.transfer_due", flows.on_transfer_due)
    engine.register("hs.medically_ready", flows.on_medically_ready)
    engine.register("hs.barrier_resolved", flows.on_barrier_resolved)
    engine.register("hs.discharge_due", flows.on_discharge_due)
    engine.register("hs.cleaning_done", flows.on_cleaning_done)
    engine.register("hs.capacity_snapshot", flows.on_capacity_snapshot)
    engine.register("hs.returning_arrival", flows.on_returning_arrival)
    engine.register("hs.night_shift_end", flows.on_night_shift_end)
    engine.on_day_start(flows.on_day_start)
    engine.on_day_end(flows.on_day_end)
    return engine


def init_state(ctx: Ctx, run_config: ProjectRunConfig) -> Emissions:
    """Day-0 batch: the whole organization (reference + snapshot classes)."""
    from .model.catalog_rows import build_day0_rows
    from .model.core import ensure_state_stores

    ensure_state_stores(ctx.state)
    params = ctx.model_params
    rows = build_day0_rows(params, ctx.day)

    # State caches (persisted in checkpoints via SimState.meta).
    meta = ctx.state.meta
    meta["facilities"] = {f["facility_id"]: f["name"] for f in rows["facility"]}
    meta["departments"] = {}
    meta["department_beds"] = {}
    meta["department_employees"] = {}
    meta["float_by_unit"] = {}
    meta["employee_type"] = {}
    meta["evs_by_facility"] = {}
    meta["beds"] = {}
    meta["compatibility"] = {}
    # JSON-native ordered set (dict keys); a Python set would serialize
    # itself to one opaque string through the checkpoint.
    meta["holidays"] = {h["holiday_date"].isoformat(): None for h in rows["holiday_calendar"]}
    meta["staffed_beds"] = {}

    meta["ed_departments"] = {}
    meta["ed_space_counts"] = {}

    per_rn_by_unit = params["workforce"]["patients_per_rn"]
    from .model.catalog_rows import SERVICE_LINE_BY_DEPT

    for dept in rows["department"]:
        unit_type = dept["unit_type"]
        # Service line comes from the same mapping the org builder uses.
        service_line_id = next(
            (
                SERVICE_LINE_BY_DEPT[name]
                for name in SERVICE_LINE_BY_DEPT
                if dept["name"].endswith(name)
            ),
            "HSRV_00000001",
        )
        meta["departments"][dept["department_id"]] = {
            "facility_id": dept["facility_id"],
            "unit_type": unit_type,
            "licensed_beds": dept["licensed_beds"],
            "per_rn": float(per_rn_by_unit.get(unit_type, 5.0)),
            "service_line_id": service_line_id,
        }
        if unit_type == "ed":
            meta["ed_departments"][dept["facility_id"]] = dept["department_id"]
            meta["ed_space_counts"][dept["facility_id"]] = dept["licensed_beds"]
    for bed in rows["bed"]:
        meta["department_beds"].setdefault(bed["department_id"], 0)
        meta["department_beds"][bed["department_id"]] += 1
        meta["beds"][bed["bed_id"]] = {
            "bed_id": bed["bed_id"],
            "department_id": bed["department_id"],
            "facility_id": None,
            "bed_type": bed["bed_type"],
            "isolation": bed["isolation_capable"],
            "status": "available",
            "encounter_id": None,
        }
    for dept_id, dept in meta["departments"].items():
        for bed in meta["beds"].values():
            if bed["department_id"] == dept_id:
                bed["facility_id"] = dept["facility_id"]
    # Incremental bed-search indexes (see flows._mark_bed).
    meta["avail_by_type"] = {}
    meta["occupied_by_dept"] = {}
    for bed in meta["beds"].values():
        meta["avail_by_type"].setdefault(bed["bed_type"], {})[bed["bed_id"]] = None
    meta["returnable"] = {}
    # The compatibility store must be JSON-native: tuples become lists.
    for compat in rows["bed_type_compatibility"]:
        meta["compatibility"].setdefault(compat["patient_class"], []).append(
            [compat["bed_type"], compat["rank"]]
        )
    for emp in rows["employee"]:
        meta["employee_type"][emp["employee_id"]] = emp["employment_type"]
        if emp["role"] == "evs":
            evs_facility = meta["departments"][emp["home_department_id"]]["facility_id"]
            meta["evs_by_facility"].setdefault(evs_facility, []).append(emp["employee_id"])
        meta["department_employees"].setdefault(emp["home_department_id"], []).append(emp)
        if emp["employment_type"] == "float":
            dept_unit = meta["departments"].get(emp["home_department_id"], {}).get("unit_type")
            if dept_unit:
                meta["float_by_unit"].setdefault(dept_unit, []).append(emp)
    # Float nurses are qualified for the units in employee_qualification.
    quals: dict[str, list[str]] = {}
    for qual in rows["employee_qualification"]:
        quals.setdefault(qual["employee_id"], []).append(qual["unit_type"])
    for unit, pool in list(meta["float_by_unit"].items()):
        meta["float_by_unit"][unit] = [e for e in pool if unit in quals.get(e["employee_id"], [])]

    emissions: Emissions = {name: value for name, value in rows.items() if not name.startswith("_")}

    # Day-0 schedule initialization: the first four weeks of published shifts
    # (a hospital at go-live already has schedules; without this the first
    # month would have zero staffed beds).
    from .model.core import Population as _Population
    from .model.flows import HospitalFlows as _Flows

    flows = _Flows(params, _Population(params, ctx.rng))
    flows.publish_initial_roster(ctx)
    for entity, extra_rows in ctx.emissions.items():
        emissions.setdefault(entity, []).extend(extra_rows)

    return emissions


from common.engine.runner import ProjectDefinition  # noqa: E402

DEFINITION = ProjectDefinition(
    name="hospital_system",
    catalog=HOSPITAL_CATALOG,
    build_engine=build_engine,
    init_state=init_state,
    sync_state=sync_state,
    revive_state=revive_state,
)
