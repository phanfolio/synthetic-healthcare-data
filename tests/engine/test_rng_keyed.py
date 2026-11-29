"""Keyed randomness tests (PLAN M2-3, ADR-003) and the .stream( ban."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np

from common.simulation.rng import RNGManager

REPO = Path(__file__).resolve().parents[2]


def test_same_key_same_draws() -> None:
    a = RNGManager(42).keyed("toy.daily_count", 739_351)
    b = RNGManager(42).keyed("toy.daily_count", 739_351)
    assert [float(x) for x in a.random(10)] == [float(x) for x in b.random(10)]


def test_different_keys_independent() -> None:
    rng = RNGManager(42)
    a = [float(x) for x in rng.keyed("toy.duration", "TOYA_00000001").random(10)]
    b = [float(x) for x in rng.keyed("toy.duration", "TOYA_00000002").random(10)]
    assert a != b


def test_keyed_streams_uncoupled_from_consumption() -> None:
    """Drawing from one keyed stream never shifts another (ADR-003 point)."""
    rng = RNGManager(42)
    first = [float(x) for x in rng.keyed("toy.duration", "TOYA_00000005").random(5)]
    # Consume a lot from other streams in between.
    for i in range(50):
        rng.keyed("toy.other", i).random(100)
    again = [float(x) for x in rng.keyed("toy.duration", "TOYA_00000005").random(5)]
    assert first == again


def test_keyed_stable_across_processes() -> None:
    code = (
        "from common.simulation.rng import RNGManager\n"
        "g = RNGManager(42).keyed('toy.daily_count', 739_351)\n"
        "print([round(float(x), 12) for x in g.random(5)])\n"
    )
    results = [
        subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, cwd=REPO
        ).stdout.strip()
        for _ in range(2)
    ]
    assert results[0] == results[1]
    assert results[0].startswith("[")


def test_seed_matters() -> None:
    a = [float(x) for x in RNGManager(42).keyed("toy.duration", "k").random(10)]
    b = [float(x) for x in RNGManager(43).keyed("toy.duration", "k").random(10)]
    assert a != b


def test_derive_seed_deterministic() -> None:
    assert RNGManager(42).derive_seed("faker.patient:TOYA_00000001") == RNGManager(42).derive_seed(
        "faker.patient:TOYA_00000001"
    )
    assert RNGManager(42).derive_seed("a") != RNGManager(42).derive_seed("b")


def test_no_sequential_streams_in_engine_or_model_code() -> None:
    """ADR-003 enforcement: engine/model code must use keyed streams only."""
    targets = [
        REPO / "common" / "engine",
        REPO / "tests" / "engine_toy",
        REPO / "projects" / "hospital_system" / "engine",
        REPO / "projects" / "hospital_system" / "model",
        REPO / "projects" / "behavioral_telehealth" / "engine",
        REPO / "projects" / "behavioral_telehealth" / "model",
    ]
    offenders: list[str] = []
    for base in targets:
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            text = path.read_text()
            if ".stream(" in text:
                offenders.append(str(path.relative_to(REPO)))
    assert not offenders, f"engine/model code uses sequential streams: {offenders}"


def test_no_salted_hash_in_model_code() -> None:
    """ADR-003 corollary: Python's salted ``hash()`` is per-process
    (PYTHONHASHSEED) and breaks cross-process determinism. The rebuild
    harness caught exactly this in the telehealth claim fee multiplier;
    the ban keeps the class of bug out."""
    import re

    targets = [
        REPO / "projects" / "hospital_system",
        REPO / "projects" / "behavioral_telehealth",
        REPO / "common" / "engine",
    ]
    offenders: list[str] = []
    pattern = re.compile(r"(?<![\w.])hash\(")
    for base in targets:
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            for lineno, line in enumerate(path.read_text().splitlines(), 1):
                if pattern.search(line) and "hashlib" not in line and "_hash" not in line:
                    offenders.append(f"{path.relative_to(REPO)}:{lineno}")
    assert not offenders, f"salted hash() calls in model code: {offenders}"


def test_keyed_generator_type() -> None:
    assert isinstance(RNGManager(1).keyed("x"), np.random.Generator)
