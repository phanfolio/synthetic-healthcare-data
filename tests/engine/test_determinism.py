"""The determinism harness (PLAN §9.2, ADR-001).

Proves the engine contract: N days with a disk round-trip of state between
every day (separate processes) produce byte-identical *content* to N days in
one process, compared by canonical row hashes; and ``rebuild --from``
re-emits identical content for re-delivery.

Runs on the toy project here; M3/M4 add parametrizations for the real
projects once their ports land.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import polars as pl
import pytest

from common.config.models import ProjectRunConfig
from common.contract.batch import batch_id_for
from common.contract.hashing import content_hash
from common.engine.runner import ProjectRunner
from tests.engine.conftest import write_toy_run

REPO = Path(__file__).resolve().parents[2]
START = date(2025, 1, 1)
DAYS = 45
THROUGH = START + timedelta(days=DAYS - 1)
REBUILD_FROM = START + timedelta(days=19)  # "day 20"


def _harvest(output_root: Path, prefix: str = "TOY") -> dict[str, str]:
    """Content hashes for every delivered (day, destination, entity[, format])."""
    import json

    hashes: dict[str, str] = {}
    storage_root = output_root / "toy_queue"

    # Landing: the control records carry the per-file content hashes.
    control_dir = storage_root / "landing" / "_control" / "batches"
    if control_dir.exists():
        for path in sorted(control_dir.glob("*.json")):
            control = json.loads(path.read_text())
            day = control["batch_date"]
            for entry in control.get("entities", []):
                for file_entry in entry.get("files", []):
                    key = f"{day}|landing|{entry['entity']}|{file_entry['format']}"
                    hashes[key] = str(file_entry["content_hash"])

    # Ground truth, latent and defects: canonical hashes from the parquet rows.
    def scan(base: str, dest: str) -> None:
        root = storage_root / base
        if not root.exists():
            return
        for path in sorted(root.rglob("*.parquet")):
            rel = path.relative_to(storage_root)
            frame = pl.read_parquet(path)
            parts = str(rel).split("/")
            day = next(p.split("=")[1] for p in parts if p.startswith("batch_date="))
            name = (
                parts[-1]
                .replace(".parquet", "")
                .replace(f"part-{batch_id_for('TOY', date.fromisoformat(day))}.", "")
            )
            hashes[f"{day}|{dest}|{name}"] = content_hash(frame.to_dicts())

    scan("ground_truth", "ground_truth")
    scan("defects", "defects")
    return hashes


def _run_cli(run_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "scripts.shd", *args, "--run", str(run_path)],
        capture_output=True,
        text=True,
        cwd=REPO,
    )


def test_determinism_one_process_vs_per_day_subprocesses(tmp_path: Path) -> None:
    """Run A (one process, memory-only) == Run B (fresh process each day)."""
    # -- Run A: one process, no state round-trip between days.
    run_a = write_toy_run(tmp_path / "a", output_root=str(tmp_path / "a" / "out"), every_days=10**6)
    config_a = ProjectRunConfig.from_yaml(run_a)
    runner_a = ProjectRunner(_definition(), config_a)
    runner_a.init()
    summaries = runner_a.advance(THROUGH)
    assert len(summaries) == DAYS
    hashes_a = _harvest(tmp_path / "a" / "out")

    # -- Run B: init, then one CLI subprocess per day with daily checkpoints.
    run_b = write_toy_run(
        tmp_path / "b", output_root=str(tmp_path / "b" / "out"), every_days=1, retain_daily=1000
    )
    result = _run_cli(run_b, "init")
    assert result.returncode == 0, result.stderr
    for i in range(DAYS):
        through = START + timedelta(days=i)
        result = _run_cli(run_b, "advance", "--through", through.isoformat())
        assert result.returncode == 0, result.stderr
    hashes_b = _harvest(tmp_path / "b" / "out")

    assert hashes_a, "Run A delivered nothing"
    assert set(hashes_a) == set(hashes_b), (
        f"delivered artifacts differ: only-A={sorted(set(hashes_a) - set(hashes_b))[:5]} "
        f"only-B={sorted(set(hashes_b) - set(hashes_a))[:5]}"
    )
    mismatches = [k for k in hashes_a if hashes_a[k] != hashes_b[k]]
    assert not mismatches, f"content differs for {mismatches[:8]}"


def test_rebuild_reproduces_identical_content(tmp_path: Path) -> None:
    """Run C: ``rebuild --from day 20`` keeps every content hash (idempotency)."""
    run_b = write_toy_run(
        tmp_path, output_root=str(tmp_path / "out"), every_days=1, retain_daily=1000
    )
    result = _run_cli(run_b, "init")
    assert result.returncode == 0, result.stderr
    for i in range(DAYS):
        through = START + timedelta(days=i)
        result = _run_cli(run_b, "advance", "--through", through.isoformat())
        assert result.returncode == 0, result.stderr
    before = _harvest(tmp_path / "out")

    result = _run_cli(run_b, "rebuild", "--from", REBUILD_FROM.isoformat())
    assert result.returncode == 0, result.stderr
    after = _harvest(tmp_path / "out")
    assert before == after


def test_seed_change_alters_event_content(tmp_path: Path) -> None:
    """Seed+1 must change at least 90% of event-table content hashes."""
    hashes: dict[int, dict[str, str]] = {}
    for seed in (42, 43):
        run = write_toy_run(
            tmp_path / f"seed{seed}",
            output_root=str(tmp_path / f"seed{seed}" / "out"),
            seed=seed,
            every_days=10**6,
        )
        config = ProjectRunConfig.from_yaml(run)
        runner = ProjectRunner(_definition(), config)
        runner.init()
        runner.advance(THROUGH)
        all_hashes = _harvest(tmp_path / f"seed{seed}" / "out")
        hashes[seed] = {k: v for k, v in all_hashes.items() if "|arrival|" in k or "|service|" in k}
    event_keys = sorted(set(hashes[42]) & set(hashes[43]))
    assert event_keys, "no event-table content to compare"
    changed = sum(1 for k in event_keys if hashes[42][k] != hashes[43][k])
    assert changed / len(event_keys) >= 0.90, (
        f"seed sensitivity too low: {changed}/{len(event_keys)} event hashes changed"
    )


# -- M3/M4: the same §9.2 contract for the real projects -----------------------
#
# The toy project above cannot catch round-trip asymmetries that only matter
# when *allocation order* comes from checkpointed state (the BT weekly remits
# assign remittance ids in ``remit_due`` dict order — found as a real one-shot
# vs rebuild divergence on 2026-11-27). These parametrizations close that gap.

_SMALL_FIXTURES = {
    "hospital_system": "tests/fixtures/hospital_small.yaml",
    "behavioral_telehealth": "tests/fixtures/telehealth_small.yaml",
}


def _real_run_path(tmp_path: Path, project: str) -> Path:
    """Small-fixture run config for a real project; defects off."""
    import yaml

    run = yaml.safe_load((REPO / f"projects/{project}/run.yaml").read_text())
    run["model_config"] = _SMALL_FIXTURES[project]
    run["output"]["root"] = str(tmp_path / "out")
    run["simulation"]["start_date"] = "2025-01-01"
    run["defects"] = {"enabled": False, "rates": {}}
    run["scenarios"] = []
    run["checkpoint"] = {"every_days": 1, "retain_daily": 60, "retain_month_end": False}
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "run.yaml"
    path.write_text(yaml.dump(run, sort_keys=False))
    return path


@pytest.mark.parametrize("project", ["hospital_system", "behavioral_telehealth"])
def test_rebuild_matches_one_shot_real_projects(tmp_path: Path, project: str) -> None:
    """A mid-run rebuild reproduces the one-shot content exactly.

    ``rebuild`` replays from the last checkpoint and compares every content
    hash (landing control records, ground truth, defect manifests); it
    raises on any drift, so this is the §9.2 fidelity proof at small scale.
    BT needs 21 days: the weekly remits only span multiple payers from the
    second Friday (Jan 17), which is where checkpoint-reordered ``remit_due``
    plan keys would reassign remittance ids.
    """
    from importlib import import_module

    defn = import_module(f"projects.{project}.project").DEFINITION
    days = {"hospital_system": 15, "behavioral_telehealth": 21}[project]
    path = _real_run_path(tmp_path / project, project)
    runner = ProjectRunner(defn, ProjectRunConfig.from_yaml(path))
    runner.init()
    runner.advance(date(2025, 1, 1) + timedelta(days=days - 1))
    # Replay the back half from its checkpoint; any divergence raises. For BT
    # the boundary sits mid-week after several ``remit_due`` plan keys exist,
    # so sorted-vs-insertion key order would reassign the Friday's ids.
    offset = {"hospital_system": 7, "behavioral_telehealth": 15}[project]
    runner.rebuild(date(2025, 1, 1) + timedelta(days=offset))
    # The run manifest must persist its entity registry (a detached-dict bug
    # once left every entity's last_batch unwritten).
    import json

    manifest = json.loads(
        (tmp_path / project / "out" / project / "manifests" / "run_manifest.json").read_text()
    )
    assert manifest["entities"], "run manifest lost its entity registry"
    assert any(entry.get("last_batch") for entry in manifest["entities"].values())


def _definition():
    from tests.engine_toy.project import DEFINITION

    return DEFINITION
