"""Benchmark harness for the live-forward engine (PLAN §9.6, M8-3).

Times the daily advance of the bootstrapped hospital and telehealth runs and
the telehealth scaling profiles (temporary output directories, 30-day windows)
and prints wall-clock timings. Numbers quoted in ``docs/reference/benchmarks.md``
must come from this script, never from memory. The legacy one-shot pipelines
and their "before" suite were retired with the telehealth pipeline; their
recorded numbers live in the docs only.

Usage:
    uv run python scripts/bench.py            # engine suite
    uv run python scripts/shd.py bench        # same, through the CLI
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: Telehealth scale profiles (providers, patients) per PLAN §9.6.
TELEHEALTH_PROFILES = [(100, 10_000), (200, 20_000), (400, 40_000)]


@dataclass
class BenchResult:
    project: str
    profile: str
    seconds: float
    rows: int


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
    parser.add_argument("--suite", choices=["after"], default="after")
    parser.add_argument("--json", action="store_true", help="emit results as JSON")
    args = parser.parse_args()

    results = suite_after()

    if args.json:
        print(json.dumps([r.__dict__ for r in results], indent=2))
        return
    print(f"{'project':<24} {'profile':<12} {'seconds':>9} {'rows':>12}")
    for r in results:
        print(f"{r.project:<24} {r.profile:<12} {r.seconds:>9.2f} {r.rows:>12}")


if __name__ == "__main__":
    main()
