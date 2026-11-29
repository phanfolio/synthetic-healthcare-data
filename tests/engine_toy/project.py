"""Toy project definition (PLAN M2-2): a 2-server queue over N days."""

from __future__ import annotations

from common.engine.runner import ProjectDefinition

from .catalog import TOY_CATALOG
from .model import build_engine, init_state

DEFINITION = ProjectDefinition(
    name="toy_queue",
    catalog=TOY_CATALOG,
    build_engine=build_engine,
    init_state=init_state,
)
