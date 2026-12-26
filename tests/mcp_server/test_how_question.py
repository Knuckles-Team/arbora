"""A question how something can be done is answered with its plan (ARBORA-FLEET-R055.1)."""

from __future__ import annotations

import pytest

from arbora.api.mcp.resolve import IntentResolver
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Effect, Verb

pytestmark = pytest.mark.spec("ARBORA-FLEET-R055.1")

_PLAN = {"op": "agents.plan", "verb": "ask", "summary": "Show which agents would do it"}
_LIST = {"op": "media.playlists.list", "verb": "ask", "summary": "List my playlists"}


def test_a_plain_question_shows_the_plan_and_starts_nothing() -> None:
    question = "how can I move my playlists"
    resolver = IntentResolver()
    routed = resolver.resolve("ask", question, [_LIST, _PLAN], scope_ref="s")
    assert (routed.op, routed.params) == ("agents.plan", {"question": question})
    spec = get_registry().get("agents.plan")
    assert spec is not None and (spec.verb, spec.effect) == (Verb.ASK, Effect.READ)

    # Who may not read plans gets no route to one, and another question none either.
    unseen = resolver.resolve("ask", question, [_LIST], scope_ref="other")
    assert unseen.op != "agents.plan"
    # One that names its connector is answered with the tools of that connector.
    named = "how can I deploy a container with container-manager"
    assert resolver.resolve("ask", named, [_PLAN], scope_ref="s").op != "agents.plan"
    listed = resolver.resolve("ask", "list my playlists", [_LIST, _PLAN], scope_ref="s")
    assert listed.op == "media.playlists.list"
