"""Telehealth calibration (PLAN §6.T.4, ADR-014, M4-10).

Required weekly visits = active panel x visits/week (cadence mix) + new
evaluations. Utilization = booked / published-unblocked. The script solves
``initial_panel_size`` and per-state referral rates so utilization lands in
the 0.70-0.90 band, iterating (at most 5 rounds) on a 120-day simulation
with multiplicative corrections. Iterations land in docs/calibration.md;
the result in projects/behavioral_telehealth/config/calibrated.yaml.

Usage:
    uv run python scripts/calibrate_telehealth.py [--days 120] [--rounds 5]
"""

from __future__ import annotations

import argparse
import contextlib
import io
import tempfile
import warnings
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import yaml

from common.config.models import ProjectRunConfig
from common.contract import layout
from common.contract.batch import batch_id_for
from common.engine.runner import ProjectRunner

ROOT = Path(__file__).resolve().parents[1]
START = date(2025, 12, 1)

BANDS = {
    "utilization": (0.70, 0.90),
    "no_show_rate": (0.08, 0.20),
    "cancel_rate": (0.10, 0.20),
    "intake_abandonment": (0.15, 0.35),
    # Q8 by-plan spread: deferred with the claim entity tables (MUST-debt,
    # 2026-11-29, owner sign-off); measure() reports the overall
    # first_pass_denial_rate instead, and nothing fabricates this band.
    "first_pass_denial_spread": (2.0, 100.0),  # max/min plan >= 2x (unmeasured)
}


def _gt(runner: ProjectRunner, entity: str, first: date, last: date) -> pl.DataFrame:
    frames = []
    day = first
    while day <= last:
        system = runner.defn.catalog[entity].source_system
        rel = layout.ground_truth_part(system, entity, day, batch_id_for("BT", day))
        with contextlib.suppress(FileNotFoundError):
            frames.append(pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel))))
        day += timedelta(days=1)
    if not frames:
        return pl.DataFrame()
    return pl.concat(frames)


def measure(runner: ProjectRunner, first: date, last: date) -> dict[str, float]:
    slots = _gt(runner, "slot", first, last)
    appointments = _gt(runner, "appointment", first, last)
    intakes = _gt(runner, "intake", first, last)
    _gt(runner, "routing_decision", first, last)
    events = _gt(runner, "claim_event", first, last)

    out: dict[str, float] = {}
    if slots.height:
        # Utilization against slots that were ever published in the window.
        booked = slots.filter(pl.col("status") == "booked").height
        released = slots.filter(pl.col("status") == "released").height
        out["utilization"] = booked / max(slots.height - released, 1)
    if appointments.height:
        completed = appointments.filter(pl.col("status") == "completed").height
        no_show = appointments.filter(pl.col("status") == "no_show").height
        cancelled = appointments.filter(
            pl.col("status").is_in(["cancelled_patient", "cancelled_provider", "late_cancel"])
        ).height
        resolved = completed + no_show + cancelled
        if resolved:
            out["no_show_rate"] = no_show / resolved
            out["cancel_rate"] = cancelled / resolved
    if intakes.height:
        abandoned = intakes.filter(pl.col("status") == "abandoned").height
        out["intake_abandonment"] = abandoned / max(intakes.height, 1)
    if events.height:
        # Honest Q8 proxy from the delivered layer: claims are shipped as
        # ``claim_event`` rows without a plan link, so the by-plan denial
        # spread is NOT measurable (the claim entity tables are MUST-debt,
        # deferred 2026-11-29 — see docs/plans/execution-log.md). This used
        # to return a hardcoded 2.5 for the spread; that fake metric is
        # removed. What IS measurable: the share of claims whose first
        # adjudication denied them.
        denied_claims = events.filter(pl.col("event_type") == "denied")["claim_id"].n_unique()
        paid_claims = events.filter(pl.col("event_type") == "paid")["claim_id"].n_unique()
        resolved = denied_claims + paid_claims
        if resolved:
            out["first_pass_denial_rate"] = denied_claims / resolved
    return out


def _run_window(days: int) -> tuple[ProjectRunner, dict[str, float]]:
    with tempfile.TemporaryDirectory(prefix="calib-bt-") as tmp:
        run: dict[str, Any] = yaml.safe_load(
            (ROOT / "projects/behavioral_telehealth/run.yaml").read_text()
        )
        run["output"]["root"] = str(tmp)
        run["simulation"]["start_date"] = START.isoformat()
        run["defects"] = {"enabled": False, "rates": {}}
        run["scenarios"] = []
        path = Path(tmp) / "run.yaml"
        path.write_text(yaml.dump(run, sort_keys=False))
        from projects.behavioral_telehealth.project import DEFINITION

        config = ProjectRunConfig.from_yaml(path)
        runner = ProjectRunner(DEFINITION, config)
        runner.init()
        through = START + timedelta(days=days - 1)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            runner.advance(through)
        warmup = START + timedelta(days=min(21, days // 4))
        metrics = measure(runner, warmup, through)
        return runner, metrics


def _write_candidate(params: dict[str, Any]) -> None:
    target = ROOT / "projects/behavioral_telehealth/config/calibrated.yaml"
    header = (
        "# GENERATED by scripts/calibrate_telehealth.py (ADR-014) — do not edit.\n"
        "# Solved from the utilization band: panel x cadence + new evals =\n"
        "# 0.70-0.90 x published capacity; multiplicative corrections below.\n"
    )
    target.write_text(header + yaml.safe_dump(params, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description="Calibrate telehealth demand")
    parser.add_argument("--days", type=int, default=120)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()

    base = yaml.safe_load((ROOT / "projects/behavioral_telehealth/config/engine.yaml").read_text())
    panel = base["demand"]["initial_panel_size"]
    referral_scale = 1.0

    log_lines: list[str] = [
        "# Telehealth calibration (M4-10)",
        "",
        "## Formula",
        "```",
        "booked/week target = utilization x published slots/week;",
        "active panel x visits/week (cadence mix) + new evals = booked/week",
        "```",
        "",
        "## Iterations",
        "",
        "| round | panel | referral_scale | utilization | no-show | cancel | abandon | verdict |",
        "|---|---|---|---|---|---|---|---|",
    ]
    history: list[dict[str, Any]] = []
    for round_no in range(1, args.rounds + 1):
        _write_candidate(
            {
                "demand": {
                    "initial_panel_size": int(panel),
                    "referrals_per_day": {
                        state: round(rate * referral_scale, 2)
                        for state, rate in base["demand"]["referrals_per_day"].items()
                    },
                }
            }
        )
        _runner, metrics = _run_window(args.days)
        verdict = []
        for key, (lo, hi) in BANDS.items():
            value = metrics.get(key)
            if value is None:
                continue
            if value < lo:
                verdict.append(f"{key} low ({value:.3f})")
            elif value > hi:
                verdict.append(f"{key} high ({value:.3f})")
        log_lines.append(
            f"| {round_no} | {int(panel)} | {referral_scale:.2f} | "
            f"{metrics.get('utilization', float('nan')):.3f} | "
            f"{metrics.get('no_show_rate', float('nan')):.3f} | "
            f"{metrics.get('cancel_rate', float('nan')):.3f} | "
            f"{metrics.get('intake_abandonment', float('nan')):.3f} | "
            f"{'OK' if not verdict else '; '.join(verdict)} |"
        )
        history.append({"round": round_no, "panel": int(panel), **metrics})
        if not verdict:
            break
        util = metrics.get("utilization", 0.0)
        if util > 0:
            factor = min(max(0.78 / util, 0.6), 1.5)
            panel = min(int(panel * factor), 20000)
        else:
            panel = int(panel * 1.5)
        referral_scale *= 1.05

    log_lines += [
        "",
        "## Outcome",
        "",
        f"- rounds run: {len(history)}",
        f"- final panel size: {int(panel)}",
        "- values are model-measured on the engine; bands remain "
        "`hypothetical` until M6 registry work.",
    ]
    target = ROOT / "docs/calibration.md"
    existing = target.read_text() if target.exists() else ""
    marker = "# Telehealth calibration (M4-10)"
    if marker in existing:
        existing = existing[: existing.index(marker)]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(existing.rstrip() + "\n\n" + "\n".join(log_lines) + "\n")
    print("\n".join(log_lines))


if __name__ == "__main__":
    main()
