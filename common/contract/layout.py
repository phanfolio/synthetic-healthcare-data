"""Output layout paths (PLAN §5.1), storage-agnostic.

All helpers return POSIX-style relative paths (no scheme, forward slashes) so
the same layout works on the local filesystem and on fsspec-backed roots
(D-7). ``Storage`` joins them onto its root.
"""

from __future__ import annotations

from datetime import date


def landing_part(
    system: str, entity: str, batch_date: date, batch_id: str, delivery_seq: int, ext: str
) -> str:
    """A landing data file part path."""
    return (
        f"landing/{system}/{entity}/batch_date={batch_date.isoformat()}/"
        f"part-{batch_id}-d{delivery_seq}.{ext}"
    )


def ground_truth_part(
    system: str, entity: str, batch_date: date, batch_id: str, ext: str = "parquet"
) -> str:
    """A ground-truth data file part (always Parquet)."""
    return (
        f"ground_truth/{system}/{entity}/batch_date={batch_date.isoformat()}/part-{batch_id}.{ext}"
    )


def latent_part(name: str, batch_date: date, batch_id: str, ext: str = "parquet") -> str:
    """A latent-variable output part (ADR-007)."""
    return f"ground_truth/latent/{name}/batch_date={batch_date.isoformat()}/part-{batch_id}.{ext}"


def scenario_log_path() -> str:
    return "ground_truth/scenarios/scenario_log.parquet"


def defect_manifest_part(batch_date: date) -> str:
    return f"defects/batch_date={batch_date.isoformat()}/defect_manifest.parquet"


def control_record_path(batch_id: str, delivery_seq: int) -> str:
    return f"landing/_control/batches/{batch_id}-d{delivery_seq}.json"


def batch_log_path() -> str:
    return "landing/_control/batch_log.ndjson"


def config_changes_path() -> str:
    return "landing/_control/config_changes.ndjson"


def validation_batch_dir(batch_date: date) -> str:
    return f"validation/batch_date={batch_date.isoformat()}"


def run_manifest_path() -> str:
    return "manifests/run_manifest.json"


def handoff_path() -> str:
    return "HANDOFF.md"


def state_dir() -> str:
    return "state"


def state_current_path() -> str:
    return "state/CURRENT"


def checkpoint_dir(day: date) -> str:
    return f"state/checkpoints/{day.isoformat()}"


def checkpoint_meta_path(day: date) -> str:
    return f"state/checkpoints/{day.isoformat()}/meta.json"


def project_output_root(root: str, project: str) -> str:
    return f"{root.rstrip('/')}/{project}"
