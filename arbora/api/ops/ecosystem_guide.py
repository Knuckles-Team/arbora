"""What a run or a harness knows of the ecosystem before it starts (ARBORA-FLEET-R170).

``ecosystem.brief`` answers the text that stands with the instructions of every agent run.
``ecosystem.lookup`` answers what fits one request: use cases, agents, connector tools and
operations with their schemas. Every door reads the same two operations, under the rights
of the person who asks. No model is asked.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import Field

from arbora.api.ops._common import Params, bound_service, build_read_op
from arbora.api.registry import OpSpec
from arbora.ecosystem.brief import compose

SCOPE = "kg:read"
BRIEF_OP = "ecosystem.brief"
LOOKUP_OP = "ecosystem.lookup"
_SERVICE = "ecosystem_guide"
_NOT_BOUND = "the ecosystem guide is not composed"


class BriefParams(Params):
    tokens: int | None = Field(default=None, ge=1_000, le=20_000)


class LookupParams(Params):
    request: str = Field(min_length=1, max_length=16_384)
    tools: int | None = Field(default=None, ge=0, le=32)
    tokens: int | None = Field(default=None, ge=500, le=20_000)


def _most(context: Any, asked: int | None, setting: str) -> int:
    """The bound that the caller names, or that of the installation."""
    return int(getattr(context.services["config"], setting) if asked is None else asked)


class GuideResult(Params):
    value: dict[str, Any]


async def handle_brief(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The brief of the caller, composed now from what the caller may use now."""
    guide = bound_service(context, _SERVICE, reason=_NOT_BOUND)
    brief = compose(
        await guide.facts(context),
        most=_most(context, params["tokens"], "brief_tokens"),
    )
    return {
        "value": {
            "text": brief.text,
            "digest": brief.digest,
            "tokens": brief.tokens,
            "left_out": dict(brief.left_out),
        }
    }


async def handle_lookup(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """What fits the words of the caller, each part from the place that decides it."""
    guide = bound_service(context, _SERVICE, reason=_NOT_BOUND)
    look = await guide.look(
        context,
        params["request"],
        tools=_most(context, params["tools"], "look_tools"),
        tokens=_most(context, params["tokens"], "look_tokens"),
    )
    return {
        "value": {
            "use_cases": [dict(one) for one in look.use_cases],
            "agents": [dict(one) for one in look.agents],
            "tools": [dict(one) for one in look.tools],
            "operations": [dict(one) for one in look.operations],
            "reason": look.reason,
            "missing": dict(look.missing),
            "connectors": look.connectors,
            "record": look.record(),
        }
    }


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id=BRIEF_OP,
            summary="Read what an agent of this installation knows before it starts",
            examples=("how do I work with this installation as an agent",),
            params=BriefParams,
            result=GuideResult,
            handler=f"{__name__}.handle_brief",
            scope=SCOPE,
        ),
        build_read_op(
            op_id=LOOKUP_OP,
            summary="Look up which use cases, agents, tools and operations fit a request",
            examples=("which use case and which tools fit my request",),
            params=LookupParams,
            result=GuideResult,
            handler=f"{__name__}.handle_lookup",
            scope=SCOPE,
        ),
    )


specs = operations
