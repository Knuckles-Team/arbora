"""The use-case catalogue served as prompts and run through the served plan operation.

ARBORA-FLEET-R099 serves every use case of the catalogue as a native MCP prompt
``usecase/<id>`` when it can run (ARBORA-FLEET-R099.2, R099.3, R101).
ARBORA-FLEET-R100 compiles a case to the served ``agents.plan_run`` requests,
one per approval phase, so independent steps run at once and every approval is
arbora's own preview-then-confirm gate.

The catalogue data itself is not part of this package: it is bundled at build
time from the pinned version of the catalogue repository
(``scripts/bundle_usecase_catalogue.py``, ARBORA-FLEET-R099.5) and read back
by :mod:`arbora.usecase.catalogue`.
"""

from __future__ import annotations

from arbora.usecase.catalogue import (
    CatalogueInvalidError,
    UsecaseCase,
    UsecaseCatalogue,
    load_usecase_catalogue,
)
from arbora.usecase.plan import compile_run
from arbora.usecase.prompts import (
    USECASE_META_KEY,
    UsecasePromptController,
    build_usecase_prompt,
    servable,
    serve_builtin_agents,
    usecase_prompt_name,
)
from arbora.usecase.runs import UsecaseRunPlan, usecase_run_plan
from arbora.usecase.step_graph import StepGraph, run_priority, step_graph_for

__all__ = [
    "USECASE_META_KEY",
    "CatalogueInvalidError",
    "StepGraph",
    "UsecaseCase",
    "UsecaseCatalogue",
    "UsecasePromptController",
    "UsecaseRunPlan",
    "build_usecase_prompt",
    "compile_run",
    "load_usecase_catalogue",
    "run_priority",
    "serve_builtin_agents",
    "servable",
    "step_graph_for",
    "usecase_prompt_name",
    "usecase_run_plan",
]
