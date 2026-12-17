"""A built-in agent is offered exactly when its capabilities have providers (ARBORA-BUILTIN-R017)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.ops import builtin_agents
from arbora.builtin_agents import BUILTIN_AGENTS
from arbora.core.builtin_offering import capability_id, offerings
from tests.builtin_agents.providers import context_providing, declarations_providing

_OP: Any = builtin_agents.operations()[0]


def _by_id() -> dict[str, Any]:
    return {spec.agent_id: spec for spec in BUILTIN_AGENTS}


@pytest.mark.spec("ARBORA-BUILTIN-R017")
def test_an_agent_is_offered_when_every_capability_has_a_provider() -> None:
    needed = {
        c
        for spec in BUILTIN_AGENTS
        if spec.agent_id == "code-cartographer"
        for c in spec.requires
    }
    offered = offerings(BUILTIN_AGENTS, declarations_providing(needed))
    assert offered["code-cartographer"].offered
    assert offered["code-cartographer"].missing == ()


@pytest.mark.spec("ARBORA-BUILTIN-R017")
def test_an_agent_with_a_capability_nobody_provides_is_not_offered_and_says_which() -> (
    None
):
    from arbora.builtin_agents import ALLOWED_REQUIRES

    providing = set(ALLOWED_REQUIRES) - {
        "marketplace",
        "maps",
        "image-gen",
        "video-gen",
        "voice",
    }
    offered = offerings(BUILTIN_AGENTS, declarations_providing(providing))
    assert not offered["seller-growth"].offered and offered[
        "seller-growth"
    ].missing == ("marketplace",)
    assert not offered["studio"].offered
    assert set(offered["studio"].missing) == {"image-gen", "video-gen"}
    assert not offered["life-admin"].offered and offered["life-admin"].missing == (
        "maps",
    )
    assert offered["fleet-ops"].offered


@pytest.mark.spec("ARBORA-BUILTIN-R017")
def test_a_fleet_with_no_declarations_offers_nothing() -> None:
    assert not any(o.offered for o in offerings(BUILTIN_AGENTS, None).values())


@pytest.mark.spec("ARBORA-BUILTIN-R017")
def test_the_class_names_the_capability_id_with_underscores() -> None:
    assert capability_id("image-gen") == "image_gen"
    assert capability_id("git") == "git"


@pytest.mark.spec("ARBORA-BUILTIN-R017")
async def test_the_served_list_says_which_agents_are_offered() -> None:
    context = context_providing({"git", "graph"})
    value = (
        await builtin_agents.handle_builtin_agents_list(context, {"tier": None}, _OP)
    )["value"]
    by_id = {a["agent_id"]: a for a in value["agents"]}
    assert by_id["code-cartographer"]["offered"] is True
    assert by_id["studio"]["offered"] is False
    assert "image-gen" in by_id["studio"]["missing_capabilities"]
