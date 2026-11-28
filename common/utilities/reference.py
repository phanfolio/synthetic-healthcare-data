from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import polars as pl
import yaml
from pydantic import BaseModel, ConfigDict, Field


class SourceEntry(BaseModel):
    """Provenance record for an external reference data source.

    Documents where a source came from, when it was retrieved, its version and
    license, and how it informs the simulation (see the source registry).
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    url: str
    retrieved_at: date | None = None
    version: str | None = None
    license: str | None = None
    purpose: str
    local_path: str | None = None  # relative to reference_data/sources


class SourceRegistry(BaseModel):
    """Collection of source provenance entries, serializable to/from YAML."""

    sources: list[SourceEntry] = Field(default_factory=list)

    def add(self, entry: SourceEntry) -> None:
        self.sources.append(entry)

    def to_yaml(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            yaml.safe_dump({"sources": [e.model_dump() for e in self.sources]}, sort_keys=False)
        )

    @classmethod
    def from_yaml(cls, path: Path) -> SourceRegistry:
        data = yaml.safe_load(path.read_text()) or []
        if isinstance(data, dict):
            data = data.get("sources", [])
        return cls.model_validate({"sources": data})


class ReferenceLoader:
    """Loads calibration and reference tables from the ``reference_data/`` tree."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def calibration(self, name: str) -> dict[str, Any]:
        """Load a YAML calibration file from ``calibration/<name>.yaml``."""
        path = self.root / "calibration" / f"{name}.yaml"
        if not path.exists():
            raise FileNotFoundError(f"calibration file not found: {path}")
        data = yaml.safe_load(path.read_text())
        return {} if data is None else data

    def table(self, name: str) -> pl.DataFrame:
        """Load a reference table from ``sources/<name>.{parquet,csv}``."""
        for ext in ("parquet", "csv"):
            path = self.root / "sources" / f"{name}.{ext}"
            if path.exists():
                return pl.read_parquet(path) if ext == "parquet" else pl.read_csv(path)
        raise FileNotFoundError(f"reference table not found: {name}")
