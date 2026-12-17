"""The use-case catalogue served as prompts and run as prioritised fan-out.

ARBORA-FLEET-R099 serves every question of the organisation's use-case
catalogue as a native MCP prompt ``usecase/<question-id>``: the native ones
from the first start, each connector question once its connectors are admitted
to the multiplexer. ARBORA-FLEET-R100 admits a use-case run with a priority
and hands the question's hop graph to the run loop's dependency-ordered
fan-out (MERISTEM-RUN-R021).

The catalogue data itself is not part of this package: it is bundled at build
time from the pinned version of the catalogue repository
(``scripts/bundle_usecase_catalogue.py``, ARBORA-FLEET-R099.5) and read back
by :mod:`arbora.usecase.catalogue`.
"""

from __future__ import annotations

from arbora.usecase.catalogue import (
    CatalogueInvalidError,
    UsecaseCatalogue,
    UsecaseQuestion,
    load_usecase_catalogue,
)
from arbora.usecase.fanout import TaskGraphFanout, task_graph_fanout
from arbora.usecase.hop_graph import UsecaseHopGraph, hop_graph_for, run_priority
from arbora.usecase.prompts import (
    USECASE_META_KEY,
    UsecasePromptController,
    build_usecase_prompt,
    serve_builtin_agents,
    usecase_prompt_name,
)
from arbora.usecase.runs import UsecaseRunPlan, start_usecase_run, usecase_run_plan

__all__ = [
    "USECASE_META_KEY",
    "CatalogueInvalidError",
    "TaskGraphFanout",
    "UsecaseCatalogue",
    "UsecaseHopGraph",
    "UsecasePromptController",
    "UsecaseQuestion",
    "UsecaseRunPlan",
    "build_usecase_prompt",
    "hop_graph_for",
    "load_usecase_catalogue",
    "run_priority",
    "serve_builtin_agents",
    "start_usecase_run",
    "task_graph_fanout",
    "usecase_prompt_name",
    "usecase_run_plan",
]
