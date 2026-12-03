"""Whole-codebase performance profiler for the day-stepped engine (cProfile).

Complements ``scripts/bench.py`` (end-to-end wall-clock only): this harness
attributes time to the *code*. For each engine project (``projects/registry.py``)
it runs three phases in a temporary output directory, each under cProfile:

  * ``init``      day-0 state + batch (``ProjectRunner.init``),
  * ``advance``   N business days (``ProjectRunner.advance``),
  * ``validate``  catalog validation of every delivered batch.

and writes to ``outputs/profiles/`` (only reports; data goes to the temp dir):

  * ``<project>_<label>_<YYYYmmdd-HHMMSS>.prof``  pstats of all phases combined
    (loadable in snakeviz / ``pstats``),
  * ``<project>_<label>_<YYYYmmdd-HHMMSS>.txt``   wall time per phase and per
    day, a milestone tree (cumulative time of the known entry points and of the
    project's own day hooks/handlers), and the top functions by cumulative and
    self time.

Wall times are measured under the profiler, so they run higher than the plain
``scripts/bench.py`` numbers.

Usage:
    uv run python scripts/profiler.py --quick --project all
    uv run python scripts/profiler.py --project behavioral_telehealth --days 60
    uv run python scripts/profiler.py --project hospital_system \\
        --lines projects.hospital_system.model.flows:HospitalFlows.on_day_start
"""

from __future__ import annotations

import argparse
import cProfile
import importlib
import io
import pstats
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, TypeVar

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # `python scripts/profiler.py` as well as `-m scripts.profiler`
    sys.path.insert(0, str(ROOT))

if TYPE_CHECKING:
    from common.engine.runner import ProjectRunner
    from projects.registry import ProjectInfo

T = TypeVar("T")

#: Static milestones: (label, file fragment, function name). Cumulative time is
#: summed over every matching function. Indented labels are children of the
#: entry above them; ``_write_day_batch`` is also called by ``init``.
ENGINE_MILESTONES: list[tuple[str, str, str]] = [
    ("ProjectRunner.init", "common/engine/runner.py", "init"),
    ("ProjectRunner.advance", "common/engine/runner.py", "advance"),
    ("  Engine.run_day", "common/engine/engine.py", "run_day"),
    (
        "  ProjectRunner._write_day_batch (init+advance)",
        "common/engine/runner.py",
        "_write_day_batch",
    ),
    (
        "    BatchWriter.write_ground_truth",
        "common/exporters/batch_writer.py",
        "write_ground_truth",
    ),
    ("    BatchWriter.write_landing", "common/exporters/batch_writer.py", "write_landing"),
    (
        "    BatchWriter.write_landing_frame",
        "common/exporters/batch_writer.py",
        "write_landing_frame",
    ),
    ("    BatchWriter.write_latent", "common/exporters/batch_writer.py", "write_latent"),
    (
        "    BatchWriter.write_defect_manifest",
        "common/exporters/batch_writer.py",
        "write_defect_manifest",
    ),
    ("    BatchWriter.write_control", "common/exporters/batch_writer.py", "write_control"),
    ("    defect injection: BatchDefectInjector.inject", "common/defects/injector.py", "inject"),
    ("    defect injection: CatalogDefectInjector.inject", "common/defects/catalog.py", "inject"),
    ("  ProjectRunner._write_checkpoint", "common/engine/runner.py", "_write_checkpoint"),
    ("    checkpoint.write_checkpoint", "common/engine/checkpoint.py", "write_checkpoint"),
    ("    checkpoint.apply_retention", "common/engine/checkpoint.py", "apply_retention"),
    ("validation: validate_batch", "common/validation/engine_validation.py", "validate_batch"),
    ("  check_catalog_frame", "common/validation/catalog_checks.py", "check_catalog_frame"),
]

#: How many of the project's own functions the milestone tree lists.
N_PROJECT_FUNCS = 8


@dataclass
class PhaseResult:
    """One profiled phase: its profile, wall time and how many days it covered."""

    name: str
    profile: cProfile.Profile
    wall: float
    days: int


def _profiled(fn: Callable[[], T]) -> tuple[T, cProfile.Profile, float]:
    prof = cProfile.Profile()
    t0 = time.perf_counter()
    result = prof.runcall(fn)
    return result, prof, time.perf_counter() - t0


def _cumtime(stats: pstats.Stats, file_frag: str, funcname: str) -> float:
    """Sum cumulative seconds of functions whose file ends with ``file_frag`` and
    whose name equals ``funcname`` (several matches add up, e.g. two injectors)."""
    total = 0.0
    for (fname, _lineno, fn), (_cc, _nc, _tt, ct, _callers) in stats.stats.items():  # type: ignore[attr-defined]
        if fn == funcname and fname.replace("\\", "/").endswith(file_frag):
            total += ct
    return total


def _project_funcs(stats: pstats.Stats, slug: str, n: int) -> list[tuple[str, float, int]]:
    """The project's own functions (model/ + project.py) ranked by cumulative time."""
    model_dir = f"/projects/{slug}/model/"
    project_py = f"/projects/{slug}/project.py"
    rows: list[tuple[str, float, int]] = []
    for (fname, _lineno, fn), (_cc, nc, _tt, ct, _callers) in stats.stats.items():  # type: ignore[attr-defined]
        path = fname.replace("\\", "/")
        if fn.startswith("<") or not (model_dir in path or path.endswith(project_py)):
            continue
        short = path.rsplit("/", 1)[-1]
        rows.append((f"{short}:{fn}", ct, nc))
    rows.sort(key=lambda r: r[1], reverse=True)
    return rows[:n]


def _milestone_tree(stats: pstats.Stats, slug: str) -> str:
    lines = [f"{'step':<56} {'cum-time':>10}"]
    for label, frag, fn in ENGINE_MILESTONES:
        lines.append(f"{label:<56} {_cumtime(stats, frag, fn):>10.3f}")
        if fn == "run_day":
            lines.append(f"  {'project hooks/handlers (model/, project.py), top by cum-time:'}")
            for name, ct, calls in _project_funcs(stats, slug, N_PROJECT_FUNCS):
                lines.append(f"{'    ' + name + f' ({calls} calls)':<56} {ct:>10.3f}")
    return "\n".join(lines)


def _pstats_text(prof_path: Path, sort: str, n: int) -> str:
    buf = io.StringIO()
    pstats.Stats(str(prof_path), stream=buf).strip_dirs().sort_stats(sort).print_stats(n)
    return buf.getvalue()


def _phase_table(phases: list[PhaseResult]) -> str:
    lines = [f"{'phase':<10} {'wall (s)':>10} {'days':>6} {'s/day':>10}"]
    for p in phases:
        per_day = f"{p.wall / p.days:>10.3f}" if p.days else f"{'-':>10}"
        lines.append(f"{p.name:<10} {p.wall:>10.2f} {p.days:>6} {per_day}")
    total = sum(p.wall for p in phases)
    lines.append(f"{'total':<10} {total:>10.2f}")
    return "\n".join(lines)


def _prepare_run_file(
    info: ProjectInfo,
    tmp: Path,
    *,
    quick: bool,
    seed: int | None,
    defects: bool | None,
) -> Path:
    """Copy the project's run.yaml into ``tmp`` with output redirected there."""
    run: dict[str, Any] = yaml.safe_load(info.run_yaml.read_text())
    model = info.small_fixture if quick else run["model_config"]
    run["model_config"] = str(ROOT / model)
    run.setdefault("output", {})["root"] = str(tmp / "out")
    if seed is not None:
        run["seed"] = seed
    if defects is not None:
        run.setdefault("defects", {})["enabled"] = defects
    path = tmp / "run.yaml"
    path.write_text(yaml.safe_dump(run, sort_keys=False))
    return path


def _build_runner(info: ProjectInfo, run_path: Path) -> ProjectRunner:
    from common.config.models import ProjectRunConfig
    from common.engine.runner import ProjectRunner

    return ProjectRunner(info.definition(), ProjectRunConfig.from_yaml(run_path))


def _resolve_function(spec: str) -> Callable[..., Any]:
    """``package.module:Qual.name`` -> the function object."""
    module_name, sep, qualname = spec.partition(":")
    if not sep or not qualname:
        raise SystemExit(f"--lines expects MODULE:QUALNAME, got {spec!r}")
    obj: Any = importlib.import_module(module_name)
    for part in qualname.split("."):
        obj = getattr(obj, part)
    return obj  # type: ignore[no-any-return]


def _line_profile(info: ProjectInfo, run_path: Path, days: int, spec: str, out: Path) -> None:
    """Line-level profile of one function during the advance phase (no cProfile)."""
    try:
        from line_profiler import LineProfiler
    except ImportError:
        raise SystemExit(
            "--lines needs line_profiler; install it with `uv pip install line_profiler`"
        ) from None

    func = _resolve_function(spec)
    runner = _build_runner(info, run_path)
    runner.init()
    through = runner.run.simulation.start_date + timedelta(days=days - 1)

    lp = LineProfiler()
    lp.add_function(func)
    lp.enable_by_count()
    try:
        runner.advance(through)
    finally:
        lp.disable_by_count()
    buf = io.StringIO()
    lp.print_stats(stream=buf)
    text = buf.getvalue()
    print(text)
    out.write_text(text)
    print(f"line profile written to {out}")


def _profile_project(
    info: ProjectInfo,
    args: argparse.Namespace,
    stamp: str,
) -> None:
    from common.validation import engine_validation

    days = 7 if args.quick else args.days
    label = f"quick-{days}d" if args.quick else f"{days}d"
    stem = args.out / f"{info.slug}_{label}_{stamp}"

    with TemporaryDirectory(prefix=f"shd-prof-{info.slug}-") as tmp_name:
        run_path = _prepare_run_file(
            info, Path(tmp_name), quick=args.quick, seed=args.seed, defects=args.defects
        )
        if args.lines:
            _line_profile(info, run_path, days, args.lines, stem.with_suffix(".lines.txt"))
            return

        runner = _build_runner(info, run_path)
        start = runner.run.simulation.start_date
        through = start + timedelta(days=days - 1)

        phases: list[PhaseResult] = []
        _, prof, wall = _profiled(runner.init)
        phases.append(PhaseResult("init", prof, wall, 1))
        _, prof, wall = _profiled(lambda: runner.advance(through))
        phases.append(PhaseResult("advance", prof, wall, days))

        findings: list[str] = []

        def validate_all() -> None:
            day = start - timedelta(days=1)
            while day <= through:
                report = engine_validation.validate_batch(runner, day)
                if not report.ok:
                    findings.append(f"{day.isoformat()}: {report.summary()}")
                day += timedelta(days=1)

        _, prof, wall = _profiled(validate_all)
        phases.append(PhaseResult("validate", prof, wall, days + 1))

        defects_on = runner.run.defects.enabled
        model_config = runner.run.model_yaml

    combined = pstats.Stats(phases[0].profile)
    combined.add(*(p.profile for p in phases[1:]))
    prof_path = stem.with_suffix(".prof")
    combined.dump_stats(str(prof_path))

    wall_total = sum(p.wall for p in phases)
    header = (
        f"=== {info.slug} {label} (wall {wall_total:.2f}s under cProfile) ===\n"
        f"seed={runner.run.seed} start={start.isoformat()} days={days} "
        f"defects={'on' if defects_on else 'off'}\n"
        f"model_config={model_config}\n"
        f"validation: {'ok' if not findings else f'{len(findings)} batch(es) with findings'}"
    )
    sections = [
        header,
        "--- phases ---\n" + _phase_table(phases),
        "--- milestone tree (cumulative seconds, all phases) ---\n"
        + _milestone_tree(combined, info.slug),
        "--- top functions by cumulative time ---\n"
        + _pstats_text(prof_path, "cumulative", args.top),
        "--- top functions by self time ---\n" + _pstats_text(prof_path, "tottime", args.top),
    ]
    if findings:
        sections.insert(
            1,
            "validation findings (per-batch catalog checks, informational):\n  "
            + "\n  ".join(findings[:10]),
        )
    report_text = "\n\n".join(sections) + "\n"
    stem.with_suffix(".txt").write_text(report_text)
    print(report_text)
    print(f"report + stats written to {stem}.(txt|prof)\n")


def build_parser() -> argparse.ArgumentParser:
    from projects.registry import PROJECTS

    parser = argparse.ArgumentParser(description="Profile the day-stepped engine projects")
    parser.add_argument("--project", choices=[*PROJECTS, "all"], default="all")
    parser.add_argument("--days", type=int, default=30, help="business days to advance")
    parser.add_argument(
        "--quick", action="store_true", help="small fixture model config and 7 days"
    )
    parser.add_argument("--seed", type=int, default=None, help="default: the run file's seed")
    parser.add_argument(
        "--defects",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="force defect injection on/off (default: the run file's setting)",
    )
    parser.add_argument("--top", type=int, default=25, help="rows in the top-function lists")
    parser.add_argument("--out", type=Path, default=ROOT / "outputs" / "profiles")
    parser.add_argument(
        "--lines",
        metavar="MODULE:QUALNAME",
        help="line-profile one function during advance (needs line_profiler; skips cProfile)",
    )
    return parser


def main() -> None:
    from projects.registry import PROJECTS

    args = build_parser().parse_args()
    if args.days < 1:
        raise SystemExit("--days must be >= 1")
    args.out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    slugs = list(PROJECTS) if args.project == "all" else [args.project]
    for slug in slugs:
        _profile_project(PROJECTS[slug], args, stamp)


if __name__ == "__main__":
    main()
