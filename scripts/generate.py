from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from common.config.models import DefectConfig, SimulationPeriod
from projects.behavioral_telehealth.config.models import BehavioralTelehealthConfig
from projects.behavioral_telehealth.pipeline import run_pipeline as bt_run
from projects.hospital_system.config.models import HospitalSystemConfig
from projects.hospital_system.pipeline import run_pipeline as hs_run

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
        choices=["behavioral_telehealth", "hospital_system", "all"],
        default="all",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, default=ROOT / "outputs")
    parser.add_argument("--no-defects", action="store_true")
    args = parser.parse_args()

    defects = None if args.no_defects else DEFAULT_DEFECTS

    if args.project in ("behavioral_telehealth", "all"):
        config = BehavioralTelehealthConfig.from_yaml(
            ROOT / "projects/behavioral_telehealth/config/default.yaml"
        )
        period = SimulationPeriod(start=date(2024, 1, 1), end=date(2024, 12, 31))
        out = bt_run(config, period, seed=args.seed, output_root=args.output, defects=defects)
        _print_result("behavioral_telehealth", out)

    if args.project in ("hospital_system", "all"):
        config = HospitalSystemConfig.from_yaml(
            ROOT / "projects/hospital_system/config/default.yaml"
        )
        period = SimulationPeriod(start=date(2024, 1, 1), end=date(2025, 12, 31))
        out = hs_run(config, period, seed=args.seed, output_root=args.output, defects=defects)
        _print_result("hospital_system", out)


if __name__ == "__main__":
    main()
