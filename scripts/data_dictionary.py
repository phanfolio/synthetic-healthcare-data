from __future__ import annotations

from pathlib import Path

from common.schemas.catalog import BEHAVIORAL_SPECS

ROOT = Path(__file__).resolve().parents[1]

# The hospital dictionary is generated from its catalog via
# `uv run python -m scripts.shd docs` (M1-5); this legacy script covers the
# telehealth legacy pipeline only until its M4 port folds it into `shd docs`.
_PROJECTS = {
    "behavioral_telehealth": BEHAVIORAL_SPECS,
}


def _field_line(f) -> str:
    parts = [f.name, f.dtype]
    if f.primary_key:
        parts.append("PK")
    if not f.required:
        parts.append("nullable")
    if f.foreign_key:
        parts.append(f"→ {f.foreign_key}")
    return "| `" + "` | `".join(parts) + "` |"


def _render(project: str, specs: dict) -> str:
    lines = [f"# Data dictionary — {project}", ""]
    for name, spec in specs.items():
        lines.append(f"## {name}")
        if spec.grain:
            lines.append(f"Grain: {spec.grain}.  ")
        lines.append(f"Source system: `{spec.source_system}`")
        lines.append("")
        lines.append("| field | type | keys |")
        lines.append("|---|---|---|")
        for f in spec.fields:
            lines.append(_field_line(f))
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    for project, specs in _PROJECTS.items():
        out = ROOT / "outputs" / project / "data_dictionary.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(_render(project, specs))
        print(f"wrote {out} ({len(specs)} entities)")


if __name__ == "__main__":
    main()
