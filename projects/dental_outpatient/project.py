"""Dental outpatient project definition on the day-stepped engine.

A fictional multi-location dental group, built to support business-analytics
work (executive scorecards, scheduling/productivity, reference-data
governance, ad hoc investigations). It is a standalone organization: its IDs
(``D`` prefixes) never collide with the hospital or telehealth projects, and
nothing here touches their code, config or random streams.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from common.config.models import ProjectRunConfig
from common.engine.engine import Ctx, Emissions, Engine
from common.engine.runner import ProjectDefinition
from common.simulation.rng import RNGManager

from .catalog import DENTAL_CATALOG
from .config.models import DentalScenarioKind, validate_params
from .model.clinical import ClinicalFlows
from .model.finance import FinanceFlows
from .model.lifecycles import MACHINES
from .model.org import OrgFlows
from .model.scheduling import SchedulingFlows
from .model.workforce import WorkforceFlows

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_params(run_config: ProjectRunConfig) -> dict[str, Any]:
    model_path = Path(run_config.model_yaml)
    if not model_path.is_absolute():
        model_path = REPO_ROOT / model_path
    params: dict[str, Any] = yaml.safe_load(model_path.read_text()) or {}
    # The run file is authoritative for the home zone (one source of truth).
    params["home_timezone"] = run_config.simulation.home_timezone
    return params


def build_engine(run_config: ProjectRunConfig) -> Engine:
    """Wire the dental engine from the run config."""
    params = _load_params(run_config)
    cfg = validate_params(params)
    # CO-3: unknown scenario kinds fail at engine build, not silently.
    for spec in run_config.scenarios:
        DentalScenarioKind(spec.kind)
    engine = Engine(
        run_config.simulation.home_timezone,
        model_params=params,
        run=run_config,
    )
    for name, machine in MACHINES.items():
        engine.register_machine(name, machine)
    org = OrgFlows(cfg, run_config.simulation.start_date)
    workforce = WorkforceFlows(cfg, org, RNGManager(run_config.seed))
    scheduling = SchedulingFlows(cfg, org, workforce)
    clinical = ClinicalFlows(cfg, org, workforce, scheduling)
    finance = FinanceFlows(cfg, org, scheduling, clinical)
    # Order matters: locations open, then staffing and availability change
    # (cancellations notify scheduling), then demand books into what's left,
    # then clinical decisions/restorative bookings and revenue-cycle events run.
    engine.on_day_start(org.on_day_start)
    engine.on_day_start(workforce.on_day_start)
    engine.on_day_start(scheduling.on_day_start)
    engine.on_day_start(clinical.on_day_start)
    engine.on_day_start(finance.on_day_start)
    engine.on_day_end(scheduling.on_day_end)
    return engine


def init_state(ctx: Ctx, run_config: ProjectRunConfig) -> Emissions:
    """Day-0 batch: reference sets, announced locations and current budgets."""
    cfg = validate_params(ctx.model_params)
    org = OrgFlows(cfg, run_config.simulation.start_date)
    org.init(ctx)
    workforce = WorkforceFlows(cfg, org, ctx.rng)
    workforce.init(ctx)
    SchedulingFlows(cfg, org, workforce).init(ctx)
    return ctx.emissions


DEFINITION = ProjectDefinition(
    name="dental_outpatient",
    catalog=DENTAL_CATALOG,
    build_engine=build_engine,
    init_state=init_state,
)
