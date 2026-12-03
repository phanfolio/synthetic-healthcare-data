"""Behavioral telehealth project definition on the engine (PLAN M4)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import yaml

from common.config.models import ProjectRunConfig
from common.engine.engine import Ctx, Emissions, Engine
from common.simulation.rng import RNGManager
from common.utilities.ids import IdAllocator
from common.utilities.money import to_cents

from .catalog import ID_PREFIXES, TELEHEALTH_CATALOG
from .model.core import (
    PATIENTS,
    Population,
    ensure_state_stores,
    revive_state,
    sync_state,
)
from .model.flows import TelehealthFlows
from .model.lifecycles import MACHINES

PROJECT_ROOT = Path(__file__).resolve().parent


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _load_params(run_config: ProjectRunConfig) -> dict[str, Any]:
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
    # The 15-plan insurance reference (F-13) is derived, not configured: the
    # plan ids feed provider network rows and claims, so every process needs
    # them identically (init, advance, rebuild).
    payer_types = ["commercial", "commercial", "commercial", "medicaid", "medicare"]
    plan_types = ["commercial_ppo", "commercial_hmo", "medicaid_mco", "medicare_advantage"]
    plans_rows: list[dict[str, Any]] = []
    n = 0
    for i, payer_type in enumerate(payer_types, start=1):
        for k in range(3):
            n += 1
            plan_type = plan_types[min(k, len(plan_types) - 1)]
            if payer_type == "medicaid":
                plan_type = "medicaid_mco"
            elif payer_type == "medicare":
                plan_type = "medicare_advantage"
            plans_rows.append(
                {
                    "plan_id": f"TPLN_{n:08d}",
                    "payer_id": f"TPAY_{i:08d}",
                    "name": f"Plan {n}",
                    "plan_type": plan_type,
                }
            )
    params["plans_rows"] = plans_rows
    # Denial rate by plan (hypothetical, §6.T.2 rule 8): deterministic per
    # plan id so every process (init/advance/rebuild) derives the same table.
    denial_by_plan: dict[str, float] = {}
    for plan in plans_rows:
        denial_by_plan[plan["plan_id"]] = round(
            0.05 + (int(plan["plan_id"].split("_")[-1]) % 10) * 0.012, 4
        )
    params.setdefault("claims", {})["denial_rate_by_plan"] = denial_by_plan
    return params


def build_engine(run_config: ProjectRunConfig) -> Engine:
    """Wire the telehealth engine from the run config."""
    params = _load_params(run_config)
    # CO-3/M0-5 enforcement at engine build: unknown scenario kinds raise.
    from .config.models import TelehealthScenarioKind

    for spec in run_config.scenarios:
        TelehealthScenarioKind(spec.kind)
    engine = Engine(
        run_config.simulation.home_timezone,
        model_params=params,
        run=run_config,
    )
    for name, machine in MACHINES.items():
        engine.register_machine(name, machine)
    population = Population(params, RNGManager(run_config.seed))
    flows = TelehealthFlows(params, population)

    engine.register("bt.intake_step", flows.on_intake_step)
    engine.on_day_start(flows.on_day_start)
    engine.on_day_end(flows.on_day_end)
    return engine


def init_state(ctx: Ctx, run_config: ProjectRunConfig) -> Emissions:
    """Day-0 batch: payers, plans, rules, fees, providers + warm panel (D-2)."""
    ensure_state_stores(ctx.state)
    params = ctx.model_params

    # -- insurance reference (M4-1): payers, 15 plans, rules, fee schedule --
    # The 15-plan insurance reference (F-13) is derived in _load_params; the
    # payer list matches it.
    payer_types = ["commercial", "commercial", "commercial", "medicaid", "medicare"]
    rows: dict[str, list[dict[str, Any]]] = {}
    payers: list[dict[str, Any]] = []
    for i, payer_type in enumerate(payer_types, start=1):
        payers.append(
            {
                "payer_id": f"TPAY_{i:08d}",
                "name": f"Payer {i}",
                "payer_type": payer_type,
            }
        )
    plans = params["plans_rows"]  # derived in _load_params (identical everywhere)
    assert len(plans) == 15, f"F-13: 15 plans required, got {len(plans)}"

    rows["payer"] = payers
    rows["plan"] = plans

    gen_seed = ctx.keyed("bt.rules", ctx.day.toordinal())
    rules: list[dict[str, Any]] = []
    fees: list[dict[str, Any]] = []
    services = ["medication_management", "therapy"]
    for plan in plans:
        for service in services:
            rules.append(
                {
                    "plan_coverage_rule_id": IdAllocator(
                        ctx.state.counters, "plan_coverage_rule", ID_PREFIXES["plan_coverage_rule"]
                    ).next_id(),
                    "plan_id": plan["plan_id"],
                    "service": service,
                    "covered": True,
                    "auth_required": gen_seed.random() < 0.3,
                    "visit_limit": None,
                }
            )
            allowed_amount = round(
                float(gen_seed.uniform(120, 320))
                * (1.0 if plan["plan_type"] != "medicaid_mco" else 0.8),
                2,
            )
            fees.append(
                {
                    "fee_schedule_id": IdAllocator(
                        ctx.state.counters, "fee_schedule", ID_PREFIXES["fee_schedule"]
                    ).next_id(),
                    "plan_id": plan["plan_id"],
                    "service_code": f"908{3 + services.index(service)}",
                    "allowed_amount": allowed_amount,
                    "allowed_amount_cents": to_cents(allowed_amount),
                }
            )
    rows["plan_coverage_rule"] = rules
    rows["fee_schedule"] = fees

    # -- providers (M4-2) --
    provider_rows = _build_providers(ctx, params)
    rows.update(provider_rows)

    # -- warm-start panel (D-2) + follow-ups from day 0 --
    flows = TelehealthFlows(params, Population(params, ctx.rng))
    # Publish the full initial slot window (day 0 .. horizon); the daily
    # hook then publishes only the new edge day of the rolling horizon.
    from .model.core import publish_slots_for_day

    horizon = params["scheduling"]["rolling_horizon_days"]
    for provider_id in ctx.state.meta["providers"]:
        for offset in range(0, horizon + 1):
            publish_slots_for_day(ctx, provider_id, ctx.day + timedelta(days=offset), params)
    flows.warm_start_panel(ctx)

    # Latent outputs for the panel (M4-5): no-show propensity per patient.
    for patient_id, row in ctx.state.meta[PATIENTS].items():
        ctx.emit(
            "latent/no_show_propensity",
            {
                "patient_id": patient_id,
                "no_show_propensity": row["no_show_propensity"],
                "accept_base": row["accept_base"],
            },
        )
    emissions: Emissions = {name: value for name, value in rows.items()}
    for entity, extra in ctx.emissions.items():
        emissions.setdefault(entity, []).extend(extra)
    return emissions


def _build_providers(ctx: Ctx, params: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    from .model.core import build_provider_network

    rows = build_provider_network(ctx, params)
    providers_meta: dict[str, Any] = {}
    for provider in rows["provider"]:
        providers_meta[provider["provider_id"]] = {
            "home_state": provider["home_state"],
            "timezone": provider["timezone"],
            "tz_patient": provider["timezone"],
        }
    ctx.state.meta["providers"] = providers_meta
    # Time-off blocks (planned) for the horizon.
    gen = ctx.keyed("bt.timeoff", ctx.day.toordinal())
    ctx.state.meta.setdefault("time_off", {})
    for provider_id in providers_meta:
        blocks = []
        for _ in range(int(gen.integers(0, 3))):
            start_day = ctx.day + timedelta(days=int(gen.integers(3, 60)))
            days = int(gen.integers(1, 8))
            from datetime import time

            from common.engine.clock import to_us

            start_us = to_us(ctx.local_dt(start_day, time(0, 0)))
            end_us = to_us(ctx.local_dt(start_day + timedelta(days=days), time(0, 0)))
            # JSON-native: instants as epoch microseconds (ADR-004 note);
            # a list (not tuple) so the checkpoint round-trip is exact.
            blocks.append([start_us, end_us])
            ctx.emit(
                "time_off",
                {
                    "time_off_id": IdAllocator(
                        ctx.state.counters, "time_off", ID_PREFIXES["time_off"]
                    ).next_id(),
                    "provider_id": provider_id,
                    "kind": "planned",
                    "start_at": _dt_of(start_us),
                    "end_at": _dt_of(end_us),
                    "published_at": ctx.now,
                    "source_created_at": ctx.now,
                    "source_updated_at": ctx.now,
                },
            )
        ctx.state.meta["time_off"][provider_id] = blocks
    return rows


def _dt_of(us: int):
    from datetime import UTC, datetime

    return datetime.fromtimestamp(us / 1_000_000, tz=UTC)


from common.engine.runner import ProjectDefinition  # noqa: E402

DEFINITION = ProjectDefinition(
    name="behavioral_telehealth",
    catalog=TELEHEALTH_CATALOG,
    build_engine=build_engine,
    init_state=init_state,
    sync_state=sync_state,
    revive_state=revive_state,
)
