"""The use-case catalogue, served as prompts and run as graphs of agents.

ARBORA-FLEET-R099 serves every use case of the catalogue as a native MCP prompt
``usecase/<id>`` when it can run (ARBORA-FLEET-R099.2, R099.3, R127).
The prompt starts ``agents.run`` with the workflow of the same name
(ARBORA-FLEET-R099.7). The run then follows the graph of the case, and each step is
done by the agent that the case names (ARBORA-FLEET-R100.4).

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
from arbora.usecase.prompts import (
    USECASE_META_KEY,
    UsecasePromptController,
    build_usecase_prompt,
    servable,
    serve_builtin_agents,
    usecase_prompt_name,
)
from arbora.usecase.step_graph import StepGraph, step_graph_for

__all__ = [
    "USECASE_META_KEY",
    "CatalogueInvalidError",
    "StepGraph",
    "UsecaseCase",
    "UsecaseCatalogue",
    "UsecasePromptController",
    "build_usecase_prompt",
    "load_usecase_catalogue",
    "serve_builtin_agents",
    "servable",
    "step_graph_for",
    "usecase_prompt_name",
]
