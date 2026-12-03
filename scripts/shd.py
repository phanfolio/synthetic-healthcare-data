"""shd — the one CLI for the synthetic healthcare data engine (ADR-011).

Usage:
    uv run python -m scripts.shd <command> --run projects/<p>/run.yaml [options]

Commands:
    init      Create state at start_date - 1 and write the day-0 batch.
    advance   Catch-up loop over every missing day (--through date|yesterday|today).
    rebuild   Restore the checkpoint for from-1, re-run, assert identical content.
    status    Through-day, last batch, counters, deferrals.
    docs      Regenerate the catalog-driven docs; --check fails when stale.

Exit codes (advance): 0 ok, 2 config mismatch, 3 ground-truth validation error.
Real projects register as they land on the engine (M3/M4); the toy project
(``toy_queue`` in tests/engine_toy/) exercises the whole flow from M2.
"""

from __future__ import annotations

import argparse
import importlib
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # `python scripts/shd.py` as well as `-m scripts.shd`
    sys.path.insert(0, str(ROOT))

from projects.registry import PROJECTS  # noqa: E402

#: project slug -> module exposing DEFINITION (ProjectDefinition). Real
#: projects come from projects/registry.py; the toy project is test-only.
PROJECT_MODULES = {
    "toy_queue": "tests.engine_toy.project",
    **{slug: f"{info.package}.project" for slug, info in PROJECTS.items()},
}


def load_definition(slug: str):
    module_name = PROJECT_MODULES.get(slug)
    if module_name is None:
        raise SystemExit(f"unknown project {slug!r}; known: {', '.join(sorted(PROJECT_MODULES))}")
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        raise SystemExit(
            f"project {slug!r} is not ported to the engine yet "
            f"(module {module_name} missing: {exc})"
        ) from exc
    return module.DEFINITION


def _resolve_through(value: str, tz_name: str) -> date:
    if value == "yesterday":
        now = datetime.now(ZoneInfo(tz_name))
        return (now - timedelta(days=1)).date()
    if value == "today":
        return datetime.now(ZoneInfo(tz_name)).date()
    return date.fromisoformat(value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="shd", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def add_run(p: argparse.ArgumentParser) -> None:
        p.add_argument("--run", required=True, type=Path, help="path to run.yaml")

    p_init = sub.add_parser("init", help="create state and the day-0 batch")
    add_run(p_init)

    p_adv = sub.add_parser("advance", help="run every missing day through a date")
    add_run(p_adv)
    p_adv.add_argument(
        "--through",
        required=True,
        help="YYYY-MM-DD | yesterday | today (in the project's home timezone)",
    )
    p_adv.add_argument(
        "--allow-config-change",
        action="store_true",
        help="resume despite config/catalog/engine identity mismatch (recorded)",
    )

    p_reb = sub.add_parser("rebuild", help="re-run from a day, proving idempotency")
    add_run(p_reb)
    p_reb.add_argument("--from", dest="from_day", required=True, help="YYYY-MM-DD")

    p_status = sub.add_parser("status", help="through-day, last batch, counters")
    add_run(p_status)

    p_docs = sub.add_parser("docs", help="regenerate catalog-driven docs")
    p_docs.add_argument("--check", action="store_true", help="fail if stale")

    p_truth = sub.add_parser("truth", help="materialize ground truth as of a day")
    add_run(p_truth)
    p_truth.add_argument("--as-of", required=True, help="YYYY-MM-DD")
    p_truth.add_argument("--entity", required=True)

    p_validate = sub.add_parser("validate", help="run validation on batches")
    add_run(p_validate)
    p_validate.add_argument("--batch", help="YYYY-MM-DD")
    p_validate.add_argument("--full", action="store_true")

    p_report = sub.add_parser("report", help="generate HANDOFF.md from metrics")
    add_run(p_report)

    sub.add_parser("bench", help="run the benchmark suite")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "docs":
        from common.docs.generate import check_generated_docs, write_generated_docs

        if args.check:
            stale = check_generated_docs(ROOT)
            if stale:
                print("generated docs are stale:")
                for item in stale:
                    print(f"  {item}")
                return 1
            print("docs in sync")
            return 0
        for path in write_generated_docs(ROOT):
            print(f"wrote {path}")
        return 0

    if args.command == "bench":
        import subprocess

        return subprocess.call([sys.executable, str(ROOT / "scripts" / "bench.py")])

    from common.config.models import ProjectRunConfig
    from common.engine.runner import DaySummary, ProjectRunner

    run_config = ProjectRunConfig.from_yaml(args.run)
    defn = load_definition(run_config.project)

    if args.command == "init":
        runner = ProjectRunner(defn, run_config)
        summary = runner.init()
        print(f"init through {summary.day.isoformat()}: {summary.entities}")
        return 0

    if args.command == "advance":
        through = _resolve_through(args.through, run_config.simulation.home_timezone)
        runner = ProjectRunner(defn, run_config)
        started = time.monotonic()

        def _progress(s: DaySummary) -> None:
            # Printed per day as it completes (a catch-up can take tens of
            # minutes); flush so piped or redirected output stays live.
            elapsed = time.monotonic() - started
            print(
                f"advanced {s.day.isoformat()}: "
                f"{sum(s.entities.values())} rows, {s.defect_rows} defects "
                f"[{elapsed:,.0f}s elapsed]",
                flush=True,
            )

        try:
            summaries = runner.advance(through, on_day=_progress)
        except Exception as exc:
            name = type(exc).__name__
            if "identity mismatch" in str(exc) or "CheckpointError" in name:
                print(f"advance failed: {exc}", file=sys.stderr)
                return 2
            print(f"advance failed: {exc}", file=sys.stderr)
            return 3
        if not summaries:
            print(f"already through {through.isoformat()}; nothing to do")
        return 0

    if args.command == "rebuild":
        from_day = date.fromisoformat(args.from_day)
        runner = ProjectRunner(defn, run_config)
        try:
            summaries = runner.rebuild(from_day)
        except Exception as exc:
            print(f"rebuild failed: {exc}", file=sys.stderr)
            return 3
        for s in summaries:
            print(
                f"rebuilt {s.day.isoformat()}: "
                f"{sum(s.entities.values())} rows, {s.defect_rows} defects"
            )
        print("idempotency verified: content hashes identical")
        return 0

    if args.command == "status":
        runner = ProjectRunner(defn, run_config)
        for key, value in runner.status().items():
            print(f"{key}: {value}")
        return 0

    if args.command == "truth":
        from common.engine import truth as truth_mod

        as_of = date.fromisoformat(args.as_of)
        runner = ProjectRunner(defn, run_config)
        frame = truth_mod.materialize(runner, as_of, args.entity)
        print(frame)
        return 0

    if args.command == "validate":
        from common.validation import engine_validation

        runner = ProjectRunner(defn, run_config)
        if args.full:
            from common.validation.report import ValidationReport

            combined = ValidationReport()
            for day, day_report in engine_validation.validate_full(runner).items():
                if not day_report.ok:
                    print(f"{day.isoformat()}: {day_report.summary()}")
                combined.add_all(day_report.findings)
            print(combined.summary())
            return 0 if combined.ok else 3
        report = engine_validation.validate_latest(runner, batch=args.batch)
        print(report.summary())
        return 0 if report.ok else 3

    if args.command == "report":
        from common.validation.handoff import generate as generate_handoff

        runner = ProjectRunner(defn, run_config)
        path = generate_handoff(runner)
        print(f"wrote {path}")
        return 0

    raise AssertionError(f"unhandled command {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
