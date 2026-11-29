"""Benchmark harness (PLAN §9.6, M0-6 "before" / M8-3 "after").

Runs each project's generation at the configured scale profiles into a
temporary output directory and prints wall-clock timings. Numbers quoted in
``docs/benchmarks.md`` must come from this script, never from memory.

Usage:
    uv run python scripts/bench.py --suite before   # legacy one-shot pipelines
    uv run python scripts/bench.py --suite after     # live-forward engine (M8-3)
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass
from datetime import UTC, date
from pathlib import Path
from tempfile import TemporaryDirectory

from common.config.models import DefectConfig, SimulationPeriod

ROOT = Path(__file__).resolve().parents[1]

DEFAULT_DEFECTS = DefectConfig(
    enabled=True,
    rates={"duplicate": 0.01, "missing": 0.01, "out_of_order": 0.005, "late_arrival": 0.01},
)

#: Telehealth scale profiles (providers, patients) per PLAN §9.6.
TELEHEALTH_PROFILES = [(100, 10_000), (200, 20_000), (400, 40_000)]


@dataclass
class BenchResult:
    project: str
    profile: str
    seconds: float
    rows: int


def _telehealth_rows(out: dict) -> int:
    return sum(len(e) for e in out["manifest"].datasets for _ in [0]) or sum(
        d.record_count for d in out["manifest"].datasets
    )


def _run_legacy_telehealth(providers: int, patients: int, out_dir: Path) -> tuple[float, int]:
    from projects.behavioral_telehealth.config.models import BehavioralTelehealthConfig
    from projects.behavioral_telehealth.pipeline import run_pipeline as bt_run

    config = BehavioralTelehealthConfig.from_yaml(
        ROOT / "projects/behavioral_telehealth/config/default.yaml"
    )
    config = config.model_copy(update={"num_providers": providers, "num_patients": patients})
    period = SimulationPeriod(start=date(2024, 1, 1), end=date(2024, 12, 31))
    start = time.perf_counter()
    out = bt_run(config, period, seed=42, output_root=out_dir, defects=DEFAULT_DEFECTS)
    seconds = time.perf_counter() - start
    rows = sum(d.record_count for d in out["manifest"].datasets)
    return seconds, rows


def suite_before() -> list[BenchResult]:
    """M0-6: baseline numbers for the legacy one-shot pipelines.

    The legacy hospital pipeline was removed with the M3 engine port; its
    "before" numbers (default profile: 7.76 s, 5,341,038 rows) were measured
    on 2026-11-28 and are recorded in docs/benchmarks.md -- not re-runnable.
    The telehealth legacy pipeline remains until its M4 port.

    Per-profile failures are recorded honestly rather than retried: the
    legacy telehealth pipeline crashes at 400/40k (seed 42) because the
    scheduler emits a DST-gap datetime (2024-03-10 02:37 America/New_York,
    spring-forward) in an undeclared ``appointment_slot.released_at`` column
    that the frame builder's gap normalization (declared columns only) does
    not cover.
    """
    results: list[BenchResult] = []
    for providers, patients in TELEHEALTH_PROFILES:
        with TemporaryDirectory(prefix="shd-bench-bt-") as tmp:
            try:
                seconds, rows = _run_legacy_telehealth(providers, patients, Path(tmp))
            except ValueError as exc:
                print(f"telehealth {providers}/{patients // 1000}k FAILED: {exc}")
                continue
        results.append(
            BenchResult("behavioral_telehealth", f"{providers}/{patients // 1000}k", seconds, rows)
        )
    return results


def suite_after() -> list[BenchResult]:  # M8-3
    """Engine-era benchmarks: bootstrap, daily advance, telehealth scaling.

    Measures PLAN §9.6 budgets against the live-forward engine. Bootstrap
    timings reuse the already-bootstrapped outputs/<project> state when the
    through-day matches; the scaling profiles run on temporary copies with
    adjusted provider counts.
    """
    import subprocess
    import sys
    import tempfile
    from datetime import date, datetime, timedelta

    results: list[BenchResult] = []
    yesterday = datetime.now(UTC).date() - timedelta(days=1)

    # Hospital default bootstrap (24 mo) — measured as the wall time of a
    # full catch-up when the state is absent; here we time the daily
    # increment on the bootstrapped state (the bootstrap total is recorded
    # in docs/benchmarks.md from the M8-1 run).
    start = time.perf_counter()
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.shd",
            "advance",
            "--run",
            "projects/hospital_system/run.yaml",
            "--through",
            yesterday.isoformat(),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if proc.returncode == 0:
        results.append(
            BenchResult("hospital_system", "daily-advance", time.perf_counter() - start, 0)
        )

    start = time.perf_counter()
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.shd",
            "advance",
            "--run",
            "projects/behavioral_telehealth/run.yaml",
            "--through",
            yesterday.isoformat(),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if proc.returncode == 0:
        results.append(
            BenchResult("behavioral_telehealth", "daily-advance", time.perf_counter() - start, 0)
        )

    # Telehealth scaling: 100/10k, 200/20k, 400/40k on temporary runs
    # (30-day windows to bound runtime; per-doubling ratio is the metric).
    for providers, patients in TELEHEALTH_PROFILES:
        with tempfile.TemporaryDirectory(prefix="shd-bench-after-") as tmp:
            run = __import__("yaml").safe_load(
                (ROOT / "projects/behavioral_telehealth/run.yaml").read_text()
            )
            run["output"]["root"] = str(tmp)
            run["simulation"]["start_date"] = "2025-12-01"
            run["defects"] = {"enabled": False, "rates": {}}
            path = Path(tmp) / "run.yaml"
            path.write_text(__import__("yaml").dump(run, sort_keys=False))
            config_mod = __import__("yaml").safe_load(
                (ROOT / "projects/behavioral_telehealth/config/engine.yaml").read_text()
            )
            config_mod["providers"]["count"] = providers
            config_mod["demand"]["initial_panel_size"] = patients
            cfg_path = Path(tmp) / "engine.yaml"
            cfg_path.write_text(__import__("yaml").dump(config_mod))
            # point the run at the temp config
            run["model_config"] = str(cfg_path)
            path.write_text(__import__("yaml").dump(run, sort_keys=False))
            start = time.perf_counter()
            proc = subprocess.run(
                [sys.executable, "-m", "scripts.shd", "init", "--run", str(path)],
                capture_output=True,
                text=True,
                cwd=ROOT,
            )
            if proc.returncode != 0:
                print(
                    f"telehealth {providers}/{patients // 1000}k init FAILED: {proc.stderr[-200:]}"
                )
                continue
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "scripts.shd",
                    "advance",
                    "--run",
                    str(path),
                    "--through",
                    (date(2025, 12, 1) + timedelta(days=29)).isoformat(),
                ],
                capture_output=True,
                text=True,
                cwd=ROOT,
            )
            if proc.returncode != 0:
                print(
                    f"telehealth {providers}/{patients // 1000}k advance FAILED: "
                    f"{proc.stderr[-200:]}"
                )
                continue
            seconds = time.perf_counter() - start
            results.append(
                BenchResult(
                    "behavioral_telehealth", f"{providers}/{patients // 1000}k-30d", seconds, 0
                )
            )
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark synthetic data generation")
    parser.add_argument("--suite", choices=["before", "after"], default="before")
    parser.add_argument("--json", action="store_true", help="emit results as JSON")
    args = parser.parse_args()

    results = suite_before() if args.suite == "before" else suite_after()

    if args.json:
        print(json.dumps([r.__dict__ for r in results], indent=2))
        return
    print(f"{'project':<24} {'profile':<12} {'seconds':>9} {'rows':>12}")
    for r in results:
        print(f"{r.project:<24} {r.profile:<12} {r.seconds:>9.2f} {r.rows:>12}")


if __name__ == "__main__":
    main()
