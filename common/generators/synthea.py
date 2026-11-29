from __future__ import annotations

import subprocess
from pathlib import Path

from pydantic import BaseModel, ConfigDict


class SyntheaConfig(BaseModel):
    """Configuration for a Synthea clinical-record generation run.

    Synthea is a Java application (https://github.com/synthetichealth/synthea);
    the ``jar`` must be downloaded separately (not bundled in this repo).
    """

    model_config = ConfigDict(extra="forbid")

    jar: Path
    output_dir: Path
    seed: int = 1
    population: int = 1
    state: str | None = None
    city: str | None = None
    modules_dir: Path | None = None
    min_age: int | None = None
    max_age: int | None = None
    reference_date: str | None = None  # YYYYMMDD


class SyntheaRunner:
    """Builds and executes Synthea CLI invocations.

    Isolated here so the clinical-foundation integration can be tested (command
    construction) without a Java runtime or the 190 MB jar present. With no
    jar (``jar_path=None``, the default in CI), :meth:`fallback_history`
    produces the built-in simplified clinical backstory instead (ADR-013).
    """

    def __init__(self, config: SyntheaConfig | None = None, jar_path: Path | None = None) -> None:
        self.config = config
        self.jar_path = jar_path
        self.available = bool(jar_path is not None and Path(jar_path).exists())

    def build_command(self) -> list[str]:
        assert self.config is not None
        cfg = self.config
        cmd = ["java", "-jar", str(cfg.jar), "-s", str(cfg.seed), "-p", str(cfg.population)]
        if cfg.min_age is not None or cfg.max_age is not None:
            lo = cfg.min_age if cfg.min_age is not None else 0
            hi = cfg.max_age if cfg.max_age is not None else 110
            cmd += ["-a", f"{lo}-{hi}"]
        if cfg.reference_date:
            cmd += ["-r", cfg.reference_date]
        if cfg.modules_dir:
            cmd += ["-d", str(cfg.modules_dir)]
        cmd.append(f"--exporter.baseDirectory={cfg.output_dir}")
        if cfg.state:
            cmd.append(cfg.state)
        if cfg.city:
            cmd.append(cfg.city)
        return cmd

    def run(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(self.build_command(), check=True, capture_output=True, text=True)

    # -- ADR-013 fallback ----------------------------------------------------

    def fallback_history(self, seed: int = 1, persons: int = 5):
        """Simplified clinical backstory rows (no Synthea jar required).

        Returns a Polars frame with Synthea-like columns (person_id, record
        type, code, description, date) generated from a seeded RNG — the
        committed ``tests/fixtures/synthea`` CSV exercises the same schema.
        """
        import numpy as np
        import polars as pl

        gen = np.random.default_rng(seed)
        rows = []
        for person in range(persons):
            n = int(gen.integers(2, 6))
            for _ in range(n):
                kind = str(gen.choice(["condition", "medication", "observation", "allergy"]))
                code = str(int(gen.integers(100000, 999999)))
                year = int(gen.integers(2015, 2024))
                month = int(gen.integers(1, 13))
                day = int(gen.integers(1, 29))
                rows.append(
                    {
                        "person_id": f"SYN-{person:05d}",
                        "record_type": kind,
                        "code": code,
                        "description": f"simplified {kind} {code}",
                        "date": f"{year:04d}-{month:02d}-{day:02d}",
                    }
                )
        return pl.DataFrame(
            rows,
            schema={
                "person_id": pl.Utf8,
                "record_type": pl.Utf8,
                "code": pl.Utf8,
                "description": pl.Utf8,
                "date": pl.Utf8,
            },
        )
