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
    construction) without a Java runtime or the 190 MB jar present.
    """

    def __init__(self, config: SyntheaConfig) -> None:
        self.config = config

    def build_command(self) -> list[str]:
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
