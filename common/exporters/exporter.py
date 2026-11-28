from __future__ import annotations

from pathlib import Path
from typing import Any

import polars as pl

_EXTENSION = {
    "parquet": "parquet",
    "csv": "csv",
    "ndjson": "ndjson",
    "jsonl": "ndjson",
    "json": "json",
}


class Exporter:
    """Writes datasets to ``outputs/<project>/<category>/<source_system>/<entity>.<fmt>``.

    ``category`` separates raw source extracts from ground truth, defects,
    checkpoints, and validation artifacts (see the architecture doc).
    """

    def __init__(self, root: Path, project: str) -> None:
        self.root = Path(root)
        self.project = project

    def path_for(self, category: str, source_system: str, entity: str, fmt: str) -> Path:
        ext = _EXTENSION[fmt]
        return self.root / self.project / category / source_system / f"{entity}.{ext}"

    def write(
        self,
        category: str,
        source_system: str,
        entity: str,
        df: pl.DataFrame,
        formats: tuple[str, ...] = ("parquet", "csv"),
    ) -> list[Path]:
        paths: list[Path] = []
        for fmt in formats:
            path = self.path_for(category, source_system, entity, fmt)
            path.parent.mkdir(parents=True, exist_ok=True)
            if fmt == "parquet":
                df.write_parquet(path)
            elif fmt == "csv":
                df.write_csv(path)
            elif fmt in ("ndjson", "jsonl"):
                df.write_ndjson(path)
            elif fmt == "json":
                df.write_json(path)
            else:
                raise ValueError(f"unsupported format: {fmt}")
            paths.append(path)
        return paths

    def write_records(
        self,
        category: str,
        source_system: str,
        entity: str,
        records: list[dict[str, Any]],
        fmt: str = "ndjson",
    ) -> Path:
        """Write a list of dict records (hierarchical/event data) directly."""
        path = self.path_for(category, source_system, entity, fmt)
        path.parent.mkdir(parents=True, exist_ok=True)
        import json

        with path.open("w") as fh:
            for rec in records:
                fh.write(json.dumps(rec, default=str) + "\n")
        return path
