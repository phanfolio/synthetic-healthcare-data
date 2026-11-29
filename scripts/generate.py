"""Legacy one-shot generator CLI (telehealth only until its M4 port).

The hospital branch was removed with the legacy hospital pipeline (M3); the
hospital is generated with the live-forward engine:

    uv run python -m scripts.shd init --run projects/hospital_system/run.yaml

This script is deleted entirely once the telehealth port lands (ADR-011).
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from common.config.models import DefectConfig, SimulationPeriod
from projects.behavioral_telehealth.config.models import BehavioralTelehealthConfig
from projects.behavioral_telehealth.pipeline import run_pipeline as bt_run

ROOT = Path(__file__).resolve().parents[1]

DEFAULT_DEFECTS = DefectConfig(
    enabled=True,
    rates={"duplicate": 0.01, "missing": 0.01, "out_of_order": 0.005, "late_arrival": 0.01},
)


def _print_result(project: str, out: dict) -> None:
    report = out["validation"]
    src = out["source_validation"]
    print(f"\n=== {project} ===")
    print(f"  ground_truth: ok={report.ok}  {report.summary()}")
    print(f"  source:       findings={src.summary()['total']} (injected defects)")
    print(f"  defects injected: {len(out['defects'])}")
    print(f"  datasets: {len(out['manifest'].datasets)} entries")
    print(f"  manifest: {out['manifest'].run_id}  config_hash={out['manifest'].config_hash[:12]}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic healthcare datasets")
    parser.add_argument(
        "--project",
        choices=["behavioral_telehealth"],
        default="behavioral_telehealth",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, default=ROOT / "outputs")
    parser.add_argument("--no-defects", action="store_true")
    args = parser.parse_args()

    defects = None if args.no_defects else DEFAULT_DEFECTS

    config = BehavioralTelehealthConfig.from_yaml(
        ROOT / "projects/behavioral_telehealth/config/default.yaml"
    )
    period = SimulationPeriod(start=date(2024, 1, 1), end=date(2024, 12, 31))
    out = bt_run(config, period, seed=args.seed, output_root=args.output, defects=defects)
    _print_result("behavioral_telehealth", out)


if __name__ == "__main__":
    main()
