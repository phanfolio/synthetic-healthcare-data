"""Hospital calibration (PLAN §6.H.4, ADR-014, M3-11).

Formula (Little's law): mean census L = lambda * W. For a department pool
with staffed beds B, target occupancy rho and mean occupied time per
admission W (LOS + boarding share + discharge delay + turnover):

    lambda = rho * B / W          (admissions/day)

ED arrivals = (lambda - elective_admissions) / admit_share, where the admit
share is sum(esi_mix * admit_probability). The script runs a 90-day
simulation, measures the bands, applies a multiplicative correction to the
facility arrival rates, and repeats (at most 5 rounds). Every iteration is
recorded in docs/calibration.md; the result lands in
projects/hospital_system/config/calibrated.yaml with this header.

Usage:
    uv run python scripts/calibrate_hospital.py [--days 90] [--rounds 5]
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
START = date(2024, 12, 1)

#: Calibration target bands (PLAN §6.H.4). All hypothetical until
#: registry-backed (M6); the script reports actual values either way.
BANDS = {
    "occupancy_inpatient": (0.75, 0.90),
    "occupancy_icu": (0.75, 0.90),
    "boarding_median_hours": (1.0, 6.0),
    "lwbs_share": (0.01, 0.05),
    "elective_cancel_no_bed": (0.005, 0.05),
    "medready_to_discharge_median_hours": (2.0, 12.0),
    "turnover_median_hours": (1.0, 3.0),
    "readmission_30d": (0.10, 0.18),
    "alos_inpatient_days": (4.0, 6.0),
}


def _gt(runner: ProjectRunner, entity: str, first: date, last: date) -> pl.DataFrame:
    frames = []
    day = first
    while day <= last:
        system = runner.defn.catalog[entity].source_system
        rel = layout.ground_truth_part(system, entity, day, batch_id_for("HS", day))
        with contextlib.suppress(FileNotFoundError):
            frames.append(pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel))))
        day += timedelta(days=1)
    if not frames:
        return pl.DataFrame()
    return pl.concat(frames)


def measure(runner: ProjectRunner, first: date, last: date) -> dict[str, float]:
    """The band metrics over [first, last] from delivered ground truth."""
    snap = _gt(runner, "capacity_snapshot", first, last)
    adt = _gt(runner, "adt_event", first, last)
    encounters = _gt(runner, "encounter", first, last)
    electives = _gt(runner, "elective_case", first, last)
    plans = _gt(runner, "discharge_plan", first, last)
    cleanings = _gt(runner, "cleaning_request", first, last)

    out: dict[str, float] = {}
    inpatient = snap.filter(
        ~pl.col("department_id").str.ends_with("000001") & (pl.col("shift_type") == "night")
    )
    if inpatient.height:
        out["occupancy_inpatient"] = float(
            inpatient["occupied_beds"].sum() / max(inpatient["staffed_beds"].sum(), 1)
        )
    icu = snap.filter(
        pl.col("department_id").str.contains("000002") & (pl.col("shift_type") == "night")
    )
    if icu.height:
        out["occupancy_icu"] = float(icu["occupied_beds"].sum() / max(icu["staffed_beds"].sum(), 1))
    decisions = (
        adt.filter(pl.col("event_type") == "admit_decision")
        .select(["encounter_id", "occurred_at"])
        .rename({"occurred_at": "dec_at"})
    )
    admissions = adt.filter(pl.col("event_type") == "admitted").select(
        ["encounter_id", "occurred_at"]
    )
    boarding = decisions.join(admissions, on="encounter_id")
    if boarding.height:
        out["boarding_median_hours"] = float(
            ((boarding["occurred_at"] - boarding["dec_at"]).dt.total_seconds() / 3600).median()
        )
    registered = adt.filter(pl.col("event_type") == "registered").height
    lwbs = adt.filter(pl.col("event_type") == "lwbs").height
    if registered:
        out["lwbs_share"] = lwbs / registered
    if electives.height:
        no_bed = electives.filter(pl.col("status") == "cancelled_no_bed").height
        completed = electives.filter(pl.col("status") == "completed").height
        if no_bed + completed:
            out["elective_cancel_no_bed"] = no_bed / (no_bed + completed)
    ready = plans.filter(
        pl.col("medically_ready_at").is_not_null() & pl.col("discharged_at").is_not_null()
    )
    if ready.height:
        out["medready_to_discharge_median_hours"] = float(
            (
                (ready["discharged_at"] - ready["medically_ready_at"]).dt.total_seconds() / 3600
            ).median()
        )
    done = cleanings.filter(pl.col("status") == "completed")
    if done.height:
        out["turnover_median_hours"] = float(
            ((done["completed_at"] - done["requested_at"]).dt.total_seconds() / 3600).median()
        )
    encounters.filter(
        pl.col("encounter_class").is_in(["ed_visit", "elective_surgical"])
        & pl.col("occurred_to").is_not_null()
        & pl.col("occurred_from").is_not_null()
    )
    # Inpatient ALOS: encounters that got admitted (ED visit class with
    # admit path) — approximate via admitted ADT to discharge ADT.
    adm = adt.filter(pl.col("event_type") == "admitted").select(["encounter_id", "occurred_at"])
    dis = adt.filter(pl.col("event_type") == "discharged").select(["encounter_id", "occurred_at"])
    stays = adm.join(dis, on="encounter_id")
    if stays.height:
        out["alos_inpatient_days"] = float(
            ((stays["occurred_at_right"] - stays["occurred_at"]).dt.total_seconds() / 86400).mean()
        )
    # 30-day readmission share: an inpatient stay beginning within 30 days
    # of a prior inpatient stay's discharge, per patient (SPEC Q8).
    if stays.height:
        patient_of = encounters.select(["encounter_id", "patient_id"])
        stays_p = stays.join(patient_of, on="encounter_id")
        readmitted = 0
        total_patients = stays_p["patient_id"].n_unique()
        for _pid, rows in stays_p.group_by("patient_id"):
            ordered = sorted(rows.to_dicts(), key=lambda r: r["occurred_at"])
            for i in range(len(ordered) - 1):
                gap = (
                    ordered[i + 1]["occurred_at"] - ordered[i]["occurred_at_right"]
                ).total_seconds()
                if 0 <= gap <= 30 * 86400:
                    readmitted += 1
                    break
        if total_patients:
            out["readmission_30d"] = readmitted / total_patients
    return out


def _run_window(params: dict[str, Any], days: int) -> tuple[ProjectRunner, dict[str, float]]:
    # The candidate lands in calibrated.yaml next to default.yaml, so the
    # standard _load_params overlay picks it up automatically (ADR-014).
    _write_candidate(params)
    with tempfile.TemporaryDirectory(prefix="calib-hs-") as tmp:
        run: dict[str, Any] = yaml.safe_load(
            (ROOT / "projects/hospital_system/run.yaml").read_text()
        )
        run["output"]["root"] = str(tmp)
        run["simulation"]["start_date"] = START.isoformat()
        run["defects"] = {"enabled": False, "rates": {}}
        run["scenarios"] = []
        path = Path(tmp) / "run.yaml"
        path.write_text(yaml.dump(run, sort_keys=False))
        config = ProjectRunConfig.from_yaml(path)
        from projects.hospital_system.project import DEFINITION

        runner = ProjectRunner(DEFINITION, config)
        runner.init()
        through = START + timedelta(days=days - 1)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            runner.advance(through)
        warmup_cut = START + timedelta(days=min(14, days // 4))
        metrics = measure(runner, warmup_cut, through)
        return runner, metrics


def _write_candidate(params: dict[str, Any]) -> Path:
    """Write the candidate calibrated.yaml next to default.yaml."""
    target = ROOT / "projects/hospital_system/config/calibrated.yaml"
    header = (
        "# GENERATED by scripts/calibrate_hospital.py (ADR-014) — do not edit.\n"
        "# Formula: lambda_fac = (rho * B_staffed / W - electives) / admit_share,\n"
        "# Little's law; corrected multiplicatively per iteration below.\n"
    )
    target.write_text(header + yaml.safe_dump(params, sort_keys=True))
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description="Calibrate hospital arrival rates")
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()

    base = yaml.safe_load((ROOT / "projects/hospital_system/config/default.yaml").read_text())
    # --- initial derivation (Little's law) ---
    admit_share = sum(
        m * p
        for m, p in zip(
            base["ed"]["esi_mix"],
            [
                base["ed"]["admit_probability_by_esi"][str(i)]
                for i in range(1, len(base["ed"]["esi_mix"]) + 1)
            ],
            strict=False,
        )
    )
    facility_ids = [f"HFAC_{i:08d}" for i in range(1, len(base["facilities"]) + 1)]
    dept_beds: dict[str, int] = {}
    for fac in base["facilities"]:
        for dept in fac["departments"]:
            dept_beds[fac["name"]] = (
                dept_beds.get(fac["name"], 0) + base["departments"][dept]["mean_beds"]
            )
    rates: dict[str, float] = {}
    los_hours = base["inpatient"]["los_hours"]["medsurg"]
    mean_stay_days = los_hours["shape"] * los_hours["scale"] / 24 * 1.15
    elective_rate = base["electives"]["bookings_per_day"]
    for i, fac in enumerate(base["facilities"], start=1):
        beds = dept_beds[fac["name"]]
        # ED beds are not inpatient; subtract them via the department table.
        ed_beds = base["departments"][fac["departments"][0]]["mean_beds"]
        inpatient_beds = beds - ed_beds
        rho = 0.93
        target_admits = rho * inpatient_beds / mean_stay_days
        ed_admits = max(target_admits - elective_rate / len(base["facilities"]), 1.0)
        rates[f"HFAC_{i:08d}"] = round(ed_admits / admit_share, 2)
    rates["default"] = round(sum(rates[f] for f in facility_ids) / len(facility_ids), 2)

    log_lines: list[str] = [
        "# Hospital calibration (M3-11)",
        "",
        "## Formula (Little's law, PLAN §6.H.4)",
        "```",
        "lambda_fac = (rho * B_inpatient / W - electives_fac) / admit_share",
        f"  admit_share = {admit_share:.4f}  (esi_mix x admit_probability)",
        f"  W = {mean_stay_days:.2f} days (medsurg gamma mean x 1.15 barrier share)",
        "```",
        "",
        "## Iterations",
        "",
        "| round | rates | occ | board h | LWBS | cancel | MRD | turn | readm | ALOS | verdict |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    history: list[dict[str, Any]] = []
    for round_no in range(1, args.rounds + 1):
        _runner, metrics = _run_window({"ed": {"arrival_rate_per_day": rates}}, args.days)
        verdict = []
        # Right-censored in short windows: report, do not steer.
        steer_bands = {k: v for k, v in BANDS.items() if k != "readmission_30d"}
        for key, (lo, hi) in steer_bands.items():
            value = metrics.get(key)
            if value is None:
                continue
            if value < lo:
                verdict.append(f"{key} low ({value:.3f} < {lo})")
            elif value > hi:
                verdict.append(f"{key} high ({value:.3f} > {hi})")
        log_lines.append(
            f"| {round_no} | {rates} | "
            f"{metrics.get('occupancy_inpatient', float('nan')):.3f} | "
            f"{metrics.get('boarding_median_hours', float('nan')):.1f} | "
            f"{metrics.get('lwbs_share', float('nan')):.4f} | "
            f"{metrics.get('elective_cancel_no_bed', float('nan')):.4f} | "
            f"{metrics.get('medready_to_discharge_median_hours', float('nan')):.1f} | "
            f"{metrics.get('turnover_median_hours', float('nan')):.1f} | "
            f"{metrics.get('readmission_30d', float('nan')):.3f} | "
            f"{metrics.get('alos_inpatient_days', float('nan')):.2f} | "
            f"{'OK' if not verdict else '; '.join(verdict)} |"
        )
        history.append({"round": round_no, "rates": dict(rates), **metrics})
        if not verdict:
            break
        # Multiplicative corrections.
        occ = metrics.get("occupancy_inpatient", 0.0)
        boarding = metrics.get("boarding_median_hours", 0.0)
        lwbs = metrics.get("lwbs_share", 0.0)
        if occ <= 0:
            factor = 1.2
        elif lwbs > 0.05:
            # ED congestion: the front door is the constraint, not demand.
            factor = 0.9
        elif occ > 0.90:
            factor = 0.85 / occ
        elif boarding is not None and boarding < 1.0:
            # No queueing pressure: push occupancy toward the band's top,
            # where the morning census trough creates real boarding.
            factor = min(1.0 + (0.885 - occ) * 2.0, 1.25)
        elif occ < 0.70:
            factor = 0.80 / occ
        else:
            factor = 1.0
        factor = min(max(factor, 0.6), 1.4)
        for fid in facility_ids:
            rates[fid] = round(rates[fid] * factor, 2)
        rates["default"] = round(sum(rates[f] for f in facility_ids) / len(facility_ids), 2)

    _write_candidate({"ed": {"arrival_rate_per_day": rates}})
    log_lines += [
        "",
        "## Outcome",
        "",
        f"- rounds run: {len(history)}",
        f"- final rates: {rates}",
        "- all values are model-measured on the engine (not asserted); the"
        " bands themselves remain `hypothetical` until M6 registry work.",
    ]
    target = ROOT / "docs/calibration.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    existing = target.read_text() if target.exists() else ""
    marker = "# Hospital calibration (M3-11)"
    if marker in existing:
        existing = existing[: existing.index(marker)]
    target.write_text(existing.rstrip() + "\n\n" + "\n".join(log_lines) + "\n")
    print("\n".join(log_lines))


if __name__ == "__main__":
    main()
