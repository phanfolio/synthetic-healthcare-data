"""The one list of engine projects.

Adding a project means adding one ``ProjectInfo`` entry here; the CLI, the
docs generator, the profiler and the cross-project tests all read this list.
Modules are imported lazily, so importing the registry stays cheap and a
broken project does not break the others' tooling.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from common.engine.runner import ProjectDefinition
    from common.schemas.dataset import DatasetSpec
    from common.simulation.state_machine import LifecycleMachine

REPO_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class ProjectInfo:
    """Static facts about one engine project."""

    slug: str
    #: Display title for docs ("Hospital system").
    title: str
    #: ADR-009 namespace letter every ID prefix starts with.
    id_letter: str
    #: Model config documented by the assumption sidecar (repo-relative).
    model_config: str
    #: Small-scale model config for fast tests (repo-relative).
    small_fixture: str
    #: Example used in the generated business-process page intro.
    lifecycle_example: str

    @property
    def package(self) -> str:
        return f"projects.{self.slug}"

    @property
    def run_yaml(self) -> Path:
        return REPO_ROOT / "projects" / self.slug / "run.yaml"

    @property
    def assumptions(self) -> str:
        return f"projects/{self.slug}/config/assumptions.yaml"

    def definition(self) -> ProjectDefinition:
        module = importlib.import_module(f"{self.package}.project")
        definition: ProjectDefinition = module.DEFINITION
        return definition

    def catalog(self) -> dict[str, DatasetSpec]:
        return self.definition().catalog

    def id_prefixes(self) -> dict[str, str]:
        prefixes: dict[str, str] = importlib.import_module(f"{self.package}.catalog").ID_PREFIXES
        return prefixes

    def machines(self) -> dict[str, LifecycleMachine]:
        module: Any = importlib.import_module(f"{self.package}.model.lifecycles")
        machines: dict[str, LifecycleMachine] = module.MACHINES
        return machines


PROJECTS: dict[str, ProjectInfo] = {
    info.slug: info
    for info in (
        ProjectInfo(
            slug="hospital_system",
            title="Hospital system",
            id_letter="H",
            model_config="projects/hospital_system/config/default.yaml",
            small_fixture="tests/fixtures/hospital_small.yaml",
            lifecycle_example="a bed going from available to occupied to dirty to cleaning",
        ),
        ProjectInfo(
            slug="behavioral_telehealth",
            title="Behavioral telehealth",
            id_letter="T",
            model_config="projects/behavioral_telehealth/config/engine.yaml",
            small_fixture="tests/fixtures/telehealth_small.yaml",
            lifecycle_example="a claim going from draft to submitted to paid",
        ),
        ProjectInfo(
            slug="dental_outpatient",
            title="Dental outpatient",
            id_letter="D",
            model_config="projects/dental_outpatient/config/engine.yaml",
            small_fixture="tests/fixtures/dental_small.yaml",
            lifecycle_example="a location going from planned to open",
        ),
    )
}


def get(slug: str) -> ProjectInfo:
    try:
        return PROJECTS[slug]
    except KeyError:
        raise KeyError(f"unknown project {slug!r}; known: {', '.join(sorted(PROJECTS))}") from None
