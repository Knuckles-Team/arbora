"""Design agent discovery and artifact reads (ARBORA-OPS-R985).

``design.agents.list`` lists the design executables the host finds on its own ``PATH`` among the
names of the setting ``design_executables`` (empty by default, so none is discovered). The
admitted skill sequence of each executor is the engine ``DesignSkillSequenceRead``; arbora admits
no skill and runs nothing. ``design.artifacts.get`` reads one engine artifact by its blob
reference; a reference the caller cannot read answers as absent.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Mapping
from typing import Any, Literal

from pydantic import Field, ValidationError

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.registry import OpSpec

SCOPE = "fleet:read"
SEQUENCE_METHOD = "DesignSkillSequenceRead"
ARTIFACT_METHOD = "DesignArtifactRead"


class PathDiscovery:
    """The one place the host reads its ``PATH``; a test substitutes ``which``."""

    def __init__(self, which: Callable[[str], str | None] = shutil.which) -> None:
        self._which = which

    def find(self, names: list[str]) -> list[dict[str, Any]]:
        """``executor_id`` and ``capabilities`` for each named executable, found or not."""
        return [
            {
                "executor_id": name,
                "capabilities": ["design"] if self._which(name) else [],
                "available": self._which(name) is not None,
            }
            for name in names
        ]


class DesignAgentsListParams(Params):
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = Field(default=None, min_length=1, max_length=512)


class DesignArtifactGetParams(Params):
    artifact_ref: str = Field(min_length=1, max_length=512)


class DesignAgent(Params):
    executor_id: str = Field(min_length=1, max_length=256)
    capabilities: list[str]
    admitted_skill_sequence: list[str]
    availability: Literal["available", "unavailable"]


class DesignAgentsPage(Params):
    agents: list[DesignAgent]
    next_cursor: str | None = None


class DesignAgentsResult(Params):
    value: DesignAgentsPage


class DesignArtifact(Params):
    artifact_ref: str = Field(min_length=1)
    #: Self-contained: it declares no external network dependency.
    manifest: dict[str, Any]
    digest: str = Field(min_length=1)
    execution_ref: str = Field(min_length=1)
    skill_revision: str = Field(min_length=1)
    source_revision: str = Field(min_length=1)


class DesignArtifactResult(Params):
    value: DesignArtifact


def _discovery(context: Any) -> PathDiscovery:
    return context.services.get("design_discovery") or PathDiscovery()


async def _sequence(context: Any, executor_id: str) -> list[str]:
    answer = await engine_send(
        context,
        SEQUENCE_METHOD,
        {"request": {"tenant": str(context.caller.tenant), "executor_id": executor_id}},
    )
    sequence = answer.get("skills") if isinstance(answer, Mapping) else None
    if not isinstance(sequence, list) or not all(isinstance(s, str) for s in sequence):
        raise unavailable("the engine skill sequence is missing or invalid")
    return list(sequence)


async def handle_design_agents_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The configured design executables, paged by name, each with its admitted sequence."""
    names = sorted(set(context.services["config"].design_executables))
    start = names.index(params["cursor"]) + 1 if params.get("cursor") in names else 0
    limit = params.get("limit", 50)
    page = names[start : start + limit]
    agents = []
    for found in _discovery(context).find(page):
        agents.append(
            {
                "executor_id": found["executor_id"],
                "capabilities": list(found["capabilities"]),
                "admitted_skill_sequence": await _sequence(
                    context, found["executor_id"]
                ),
                "availability": "available" if found["available"] else "unavailable",
            }
        )
    more = start + limit < len(names)
    return {"value": {"agents": agents, "next_cursor": page[-1] if more else None}}


async def handle_design_artifacts_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """One artifact; an unreadable reference is indistinguishable from an absent one."""
    answer = await engine_send(
        context,
        ARTIFACT_METHOD,
        {
            "request": {
                "tenant": str(context.caller.tenant),
                "artifact_ref": params["artifact_ref"],
            }
        },
    )
    if not isinstance(answer, Mapping) or not answer:
        raise OperationRefused("NOT_FOUND")
    try:
        artifact = DesignArtifact.model_validate(dict(answer))
    except ValidationError:
        raise unavailable("the engine artifact is missing a field") from None
    return {"value": artifact.model_dump(mode="json")}


def operations() -> tuple[OpSpec, ...]:
    module = "arbora.api.ops.design"
    return (
        build_read_op(
            op_id="design.agents.list",
            summary="List the design agents the host finds, with their admitted skills",
            examples=("list the design agents",),
            params=DesignAgentsListParams,
            result=DesignAgentsResult,
            handler=f"{module}.handle_design_agents_list",
            scope=SCOPE,
        ),
        build_read_op(
            op_id="design.artifacts.get",
            summary="Read one design artifact by its engine reference",
            examples=("show this design artifact",),
            params=DesignArtifactGetParams,
            result=DesignArtifactResult,
            handler=f"{module}.handle_design_artifacts_get",
            scope=SCOPE,
        ),
    )


specs = operations

__all__ = [
    "PathDiscovery",
    "handle_design_agents_list",
    "handle_design_artifacts_get",
    "operations",
    "specs",
]
