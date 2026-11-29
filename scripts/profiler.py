"""Whole-codebase performance profiler (cProfile + per-phase attribution).

Complements ``scripts/bench.py`` (which only reports end-to-end wall-clock): this
harness attributes time to the *code*. For each project/scale it runs the full
pipeline (generate → frames → validate → export ground truth + source → defect
inject) under cProfile and emits:

  * a pstats ``.prof`` file (loadable in snakeviz / ``pstats``),
  * a text report of the top functions by cumulative and self time,
  * a milestone tree: cumulative time of each known pipeline entry point, so the
    dominant stage and the hot sub-step inside it are obvious at a glance.

Usage:
    uv run python scripts/profiler.py --project behavioral_telehealth
    uv run python scripts/profiler.py --project all --scale 200
    uv run python scripts/profiler.py --quick --project hospital_system
"""

from __future__ import annotations

import argparse
import cProfile
import io
import pstats
import time
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from common.config.models import DefectConfig, SimulationPeriod

ROOT = Path(__file__).resolve().parents[1]

DEFAULT_DEFECTS = DefectConfig(
    enabled=True,
    rates={"duplicate": 0.01, "missing": 0.01, "out_of_order": 0.005, "late_arrival": 0.01},
)

N_TOP = 25


def _bt_config(providers: int, patients: int):
    from projects.behavioral_telehealth.config.models import BehavioralTelehealthConfig

    cfg = BehavioralTelehealthConfig.from_yaml(
        ROOT / "projects/behavioral_telehealth/config/default.yaml"
    )
    return cfg.model_copy(update={"num_providers": providers, "num_patients": patients})


def _hs_config():
    from projects.hospital_system.config.models import HospitalSystemConfig

    return HospitalSystemConfig.from_yaml(ROOT / "projects/hospital_system/config/default.yaml")


def _run_bt(providers: int, patients: int, quick: bool):
    from projects.behavioral_telehealth.pipeline import generate, run_pipeline

    cfg = _bt_config(providers, patients)
    period = SimulationPeriod(start=date(2024, 1, 1), end=date(2024, 12, 31))
    if quick:
        generate(cfg, period, 42)
    else:
        with TemporaryDirectory(prefix="shd-prof-bt-") as tmp:
            run_pipeline(cfg, period, seed=42, output_root=Path(tmp), defects=DEFAULT_DEFECTS)


def _run_hs(quick: bool):
    from projects.hospital_system.pipeline import generate, run_pipeline

    cfg = _hs_config()
    period = SimulationPeriod(start=date(2024, 1, 1), end=date(2025, 12, 31))
    if quick:
        generate(cfg, period, 42)
    else:
        with TemporaryDirectory(prefix="shd-prof-hs-") as tmp:
            run_pipeline(cfg, period, seed=42, output_root=Path(tmp), defects=DEFAULT_DEFECTS)


#: Milestones: (file fragment, funcname). Cumulative time is summed over every
#: matching function (handles e.g. validate() called for both gt and source).
#: Entries are siblings under their parent, so cumulative time does not double
#: count within a level.
BT_MILESTONES: list[tuple[str, str, str]] = [
    ("generate", "pipeline.py", "generate"),
    ("  patients", "patient.py", "patients"),
    ("  coverage", "patient.py", "coverage"),
    ("  intakes", "patient.py", "intakes"),
    ("  providers", "provider.py", "providers"),
    ("  licenses", "provider.py", "licenses"),
    ("  network_participation", "provider.py", "network_participation"),
    ("  schedules", "schedule.py", "schedules"),
    ("  time_off", "schedule.py", "time_off"),
    ("  slots", "schedule.py", "slots"),
    ("  SchedulingSimulation.run", "scheduling.py", "run"),
    ("  encounters", "clinical.py", "encounters"),
    ("  assessments", "clinical.py", "assessments"),
    ("  ClaimsSimulation.run", "claims.py", "run"),
    ("to_frames", "pipeline.py", "to_frames"),
    ("validate (gt+source)", "pipeline.py", "validate"),
    ("exporter.write", "exporter.py", "write"),
    ("file_checksum", "manifest.py", "file_checksum"),
    ("defect inject", "defects.py", "inject"),
]

HS_MILESTONES: list[tuple[str, str, str]] = [
    ("generate", "pipeline.py", "generate"),
    ("  facilities/departments/beds", "org.py", "facilities"),
    ("  departments", "org.py", "departments"),
    ("  beds", "org.py", "beds"),
    ("  patients", "patient.py", "patients"),
    ("  employees", "workforce.py", "employees"),
    ("  shifts", "workforce.py", "shifts"),
    ("  AdtSimulation.run", "adt.py", "run"),
    ("  encounters", "clinical.py", "encounters"),
    ("  staffing_costs", "finance.py", "staffing_costs"),
    ("to_frames", "pipeline.py", "to_frames"),
    ("validate (gt+source)", "pipeline.py", "validate"),
    ("exporter.write", "exporter.py", "write"),
    ("file_checksum", "manifest.py", "file_checksum"),
    ("defect inject", "defects.py", "inject"),
]


def _cumtime(prof: cProfile.Profile, file_frag: str, funcname: str) -> float:
    """Sum cumulative seconds for functions whose file ends with file_frag and
    whose name equals funcname."""
    total = 0.0
    for (fname, _lineno, fn), (_cc, _nc, _tt, ct, _callers) in pstats.Stats(prof).stats.items():
        if fn == funcname and fname.endswith(file_frag):
            total += ct
    return total


def _milestone_tree(prof: cProfile.Profile, milestones: list[tuple[str, str, str]]) -> None:
    print(f"{'step':<34} {'cum-time':>10}")
    for label, frag, fn in milestones:
        t = _cumtime(prof, frag, fn)
        print(f"{label:<34} {t:>10.3f}")


def _pstats_text(prof: cProfile.Profile, sort: str, n: int) -> str:
    buf = io.StringIO()
    pstats.Stats(prof, stream=buf).strip_dirs().sort_stats(sort).print_stats(n)
    return buf.getvalue()


def _report(prof: cProfile.Profile, stats_file: Path, label: str, wall: float) -> None:
    with open(stats_file.with_suffix(".txt"), "w") as fh:
        s = pstats.Stats(prof, stream=fh)
        s.sort_stats("cumulative").print_stats(N_TOP)
        s.sort_stats("tottime").print_stats(N_TOP)

    print(f"\n=== {label} (wall {wall:.2f}s) ===")
    milestones = BT_MILESTONES if "behavioral" in label else HS_MILESTONES
    _milestone_tree(prof, milestones)
    print("\n--- top functions by cumulative time ---")
    print(_pstats_text(prof, "cumulative", N_TOP))
    print("--- top functions by self time ---")
    print(_pstats_text(prof, "tottime", N_TOP))
    print(f"report + stats written to {stats_file}")


def _line_profile_bt(providers: int, patients: int) -> None:
    """Line-level profile of the telehealth scheduler hot path (no source edits)."""
    from line_profiler import LineProfiler

    from projects.behavioral_telehealth.pipeline import generate
    from projects.behavioral_telehealth.simulation.scheduling import SchedulingSimulation

    cfg = _bt_config(providers, patients)
    period = SimulationPeriod(start=date(2024, 1, 1), end=date(2024, 12, 31))

    lp = LineProfiler()
    lp.add_function(SchedulingSimulation.run)
    lp.add_function(SchedulingSimulation._find_slot)
    lp.enable_by_count()
    try:
        generate(cfg, period, 42)
    finally:
        lp.disable_by_count()
    lp.print_stats()


def main() -> None:
    parser = argparse.ArgumentParser(description="Profile synthetic data pipelines")
    parser.add_argument(
        "--project",
        choices=["behavioral_telehealth", "hospital_system", "all"],
        default="all",
    )
    parser.add_argument("--scale", type=int, default=100, help="telehealth provider count")
    parser.add_argument("--quick", action="store_true", help="profile generate() only")
    parser.add_argument(
        "--lines", action="store_true", help="line-level profile (line_profiler) of the scheduler"
    )
    parser.add_argument("--out", type=Path, default=ROOT / "outputs" / "profiles")
    args = parser.parse_args()

    if args.lines:
        if args.project not in ("behavioral_telehealth", "all"):
            raise SystemExit("--lines is only implemented for behavioral_telehealth")
        _line_profile_bt(args.scale, args.scale * 100)
        return

    args.out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")

    targets: list[tuple[str, int, int]] = []
    if args.project in ("behavioral_telehealth", "all"):
        targets.append(("behavioral_telehealth", args.scale, args.scale * 100))
    if args.project in ("hospital_system", "all"):
        targets.append(("hospital_system", 0, 0))

    for name, providers, patients in targets:
        if name == "behavioral_telehealth":
            label = f"{name} {providers}/{patients // 1000}k" + (
                " (generate only)" if args.quick else ""
            )
            fn = lambda: _run_bt(providers, patients, args.quick)
        else:
            label = f"{name} default" + (" (generate only)" if args.quick else "")
            fn = lambda: _run_hs(args.quick)

        prof = cProfile.Profile()
        t0 = time.perf_counter()
        prof.runcall(fn)
        wall = time.perf_counter() - t0

        stem = args.out / f"{name}_{providers or 'default'}_{stamp}.prof"
        prof.dump_stats(stem)
        _report(prof, stem, label, wall)


if __name__ == "__main__":
    main()
