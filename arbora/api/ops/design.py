"""Design agent discovery and artifact reads (ARBORA-OPS-R985).

``design.agents.list`` names the executables the host finds on its own ``PATH``
among ``design_executables`` (empty by default, so none is discovered; the
browser never probes) and joins each to the skill sequence the engine admits
for it (``DesignSkillSequenceRead``). ``design.artifacts.get`` reads one
engine-stored artifact by its blob reference (``DesignArtifactRead``).
Arbora admits no skill and runs nothing.

PIN-LAG (MEDULLA-MEDIA-VOCAB-R001.104): the pinned engine lacks both reads, so
each refuses ``UNAVAILABLE`` until the re-pin.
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
SKILLS_METHOD = "DesignSkillSequenceRead"
ARTIFACT_METHOD = "DesignArtifactRead"

#: The one injected port that finds an executable on ``PATH``; tests replace it.
PathFinder = Callable[[str], str | None]


class AgentsListParams(Params):
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = Field(default=None, min_length=1, max_length=256)


class ArtifactGetParams(Params):
    artifact_ref: str = Field(min_length=1, max_length=512)


class DesignAgent(Params):
    executor_id: str
    capabilities: list[str]
    admitted_skill_sequence: list[str]
    availability: Literal["available", "unavailable"]


class DesignArtifact(Params):
    artifact_ref: str
    manifest: dict[str, Any]
    digest: str
    execution_ref: str
    skill_revision: str
    source_revision: str


class DesignResult(Params):
    value: dict[str, Any]


def _finder(context: Any) -> PathFinder:
    services = getattr(context, "services", None) or {}
    port = services.get("design_path")
    return port if callable(port) else shutil.which


def _sequence(answer: Any) -> list[str]:
    rows = (
        answer.get("admitted_skill_sequence") if isinstance(answer, Mapping) else None
    )
    if not isinstance(rows, list) or not all(isinstance(row, str) for row in rows):
        raise unavailable("engine skill sequence malformed")
    return list(rows)


async def handle_design_agents_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The configured executables, found or not, a page at a time ordered by id."""
    names = sorted(set(context.services["config"].design_executables))
    after = params.get("cursor")
    if after is not None:
        names = [name for name in names if name > after]
    page = names[: params["limit"]]
    find = _finder(context)
    agents: list[dict[str, Any]] = []
    for name in page:
        if find(name) is None:
            agents.append(
                DesignAgent(
                    executor_id=name,
                    capabilities=[],
                    admitted_skill_sequence=[],
                    availability="unavailable",
                ).model_dump(mode="json")
            )
            continue
        answer = await engine_send(
            context, SKILLS_METHOD, {"request": {"executor_id": name}}
        )
        agents.append(
            DesignAgent(
                executor_id=name,
                capabilities=[name],
                admitted_skill_sequence=_sequence(answer),
                availability="available",
            ).model_dump(mode="json")
        )
    more = len(names) > len(page)
    return {"value": {"agents": agents, "next_cursor": page[-1] if more else None}}


async def handle_design_artifacts_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """One artifact by reference; a reference the caller cannot read answers as absent."""
    answer = await engine_send(
        context, ARTIFACT_METHOD, {"request": {"artifact_ref": params["artifact_ref"]}}
    )
    if answer is None:
        raise OperationRefused("NOT_FOUND", {"artifact_ref": params["artifact_ref"]})
    try:
        artifact = DesignArtifact.model_validate(answer)
    except ValidationError:
        raise unavailable("engine artifact malformed") from None
    if artifact.manifest.get("external_dependencies"):
        raise unavailable("artifact declares an external network dependency")
    return {"value": artifact.model_dump(mode="json")}


def operations() -> tuple[OpSpec, ...]:
    module = "arbora.api.ops.design"
    return (
        build_read_op(
            op_id="design.agents.list",
            summary="List the design agents this host can run",
            examples=("which design agents are available",),
            params=AgentsListParams,
            result=DesignResult,
            handler=f"{module}.handle_design_agents_list",
            scope=SCOPE,
        ),
        build_read_op(
            op_id="design.artifacts.get",
            summary="Read one stored design artifact by reference",
            examples=("open this design artifact",),
            params=ArtifactGetParams,
            result=DesignResult,
            handler=f"{module}.handle_design_artifacts_get",
            scope=SCOPE,
        ),
    )


specs = operations

__all__ = [
    "AgentsListParams",
    "ArtifactGetParams",
    "handle_design_agents_list",
    "handle_design_artifacts_get",
    "operations",
    "specs",
]
