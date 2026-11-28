from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class DatasetEntry(BaseModel):
    name: str
    source_system: str
    category: str
    format: str
    record_count: int
    checksum: str


class GenerationManifest(BaseModel):
    """Metadata describing a single generation run (see architecture §25)."""

    project: str
    run_id: str
    seed: int
    config_hash: str
    period_start: date
    period_end: date
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source_versions: dict[str, str] = Field(default_factory=dict)
    datasets: list[DatasetEntry] = Field(default_factory=list)
    validation: dict[str, Any] = Field(default_factory=dict)

    def add_dataset(self, entry: DatasetEntry) -> None:
        self.datasets.append(entry)

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2))


def file_checksum(path: Path, chunk_size: int = 1 << 20) -> str:
    """SHA-256 of a file, read in chunks."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()
