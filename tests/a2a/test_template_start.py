"""A person starts an agent from the template of a connector (ARBORA-BUILTIN-R096).

The templates come from the engine's import of a connector pack. The store here is a
stand-in with the records that the import writes.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.agent_start import (
    DEFINITION_KEY,
    TEMPLATE_KEY,
    AgentStartRefused,
    AgentStarts,
    admitted_definition,
)
from arbora.a2a.routing import OrchestratorA2ARouter
from arbora.a2a.template_start import TEMPLATE_MODE, route_of
from arbora.api.domain.a2a.models import A2AMessage, A2ARouteDecision
from arbora.mcp_server.process_send import require_own
from arbora.run_origin import agent_run
from arbora.security.actor_context import ActorType
from arbora.security.run_tool_subset import bind_run_tool_subset

pytestmark = [pytest.mark.real_agent_check, pytest.mark.spec("ARBORA-BUILTIN-R096")]

TENANT = "t"
TEMPLATE = "papers-mcp/librarian"
ROUTE = A2ARouteDecision(agent_name=TEMPLATE, selection_mode=TEMPLATE_MODE)
PROMPT = {
    "identity": {"role": "Librarian", "goal": "Find the right paper."},
    "instructions": {"core_directive": "Search first, then answer."},
}
SKILL = "---\nname: citing\n---\nCite each source.\n"
CONDUCT = {
    "guardrails": {
        "approval_required": ["call papers_send", "sending to a stranger"],
        "never": ["call papers_delete", "print a secret"],
    },
    "outputs": ["a list of papers"],
}


def _digest(value: Any) -> str:
    raw = value if isinstance(value, bytes) else json.dumps(value).encode()
    return "sha256:" + hashlib.sha256(raw).hexdigest()


class Store:
    """The engine's records of one imported pack."""

    def __init__(self) -> None:
        self.bodies: dict[str, bytes] = {}
        self.parts: dict[str, dict[str, Any]] = {}
        self.template: dict[str, Any] | None = {
            "template_id": TEMPLATE,
            "entry_revision": 3,
            "version": "entry-3",
            "lifecycle": "published",
            "blocked": None,
            "origin": {
                "kind": "pack_prompt",
                "connector": "papers-mcp",
                "prompt": "librarian",
            },
            "missing_tools": ["papers_gone"],
            "base": {
                "system_prompt": self.part("prompt/librarian", json.dumps(PROMPT)),
                "skills": [self.part("skill/citing", SKILL)],
                "tools": [
                    self.part(f"tool/{name}", name)
                    for name in ("papers_find", "papers_send", "papers_delete", "a%2Fb")
                ],
                "runtime": {"conduct": CONDUCT},
                "source_revision_digest": "sha256:pack",
            },
        }
        self.away = False

    def part(self, name: str, body: str) -> dict[str, str]:
        component = f"mcp:papers-mcp/{name}"
        self.bodies[component] = body.encode()
        self.parts[component] = {
            "component_id": component,
            "definition_digest": _digest([name, body]),
            "content_digest": _digest(body.encode()),
            "entry_revision": 1,
            "lifecycle": "published",
        }
        digest = self.parts[component]["definition_digest"]
        return {"component_id": component, "definition_digest": digest}

    async def send(self, method: str, params: dict[str, Any], tenant: str) -> Any:
        require_own(method, params)
        assert tenant == TENANT
        if self.away:
            raise ConnectionError("the engine is away")
        op = params["op"]
        if method == "AgentTemplate":
            if self.template is None or op["template_id"] != TEMPLATE:
                return None
            return {**self.template, "definition_digest": _digest(self.template)}
        component = op.get("component_id") or op["request"]["component_id"]
        row = self.parts[component]
        answers = {
            "current": row,
            "history": [row],
            "content": {"body": list(self.bodies[component])},
        }
        return answers[op["op"]]


def person(**changes: Any) -> Any:
    actor = {
        "actor_type": ActorType.HUMAN,
        "authority_mode": "verified",
        "delegated": False,
        "verified_service": False,
        **changes,
    }
    return SimpleNamespace(tenant=TENANT, actor=SimpleNamespace(**actor))


def starts(store: Store, require: Callable[[str], None] | None = None) -> AgentStarts:
    held = AgentStarts()
    held.bind(store.send, lambda: "process", str, require or (lambda _name: None))
    return held


async def refused(held: AgentStarts, session: Any = None, route: Any = ROUTE) -> str:
    with pytest.raises(AgentStartRefused) as caught:
        await held.check_start(route, session or person())
    return caught.value.reason


async def test_a_person_starts_an_agent_from_a_template() -> None:
    store = Store()
    held = starts(store)
    checked = await held.check_start(ROUTE, person())
    assert checked.name == TEMPLATE
    assert checked.tools == ("find", "act")
    limits = checked.limits
    assert limits.tools == {
        "papers-mcp/papers_find",
        "papers-mcp/papers_send",
        "papers-mcp/papers_delete",
        "papers-mcp/a/b",
    }
    text = checked.instructions
    assert (
        text.index("Role: Librarian") < text.index("Search first") < text.index("Cite")
    )
    assert "print a secret" in text and "a list of papers" in text
    assert "name: citing" not in text
    record = admitted_definition(checked)
    assert record[DEFINITION_KEY] == checked.definition_digest
    assert record[TEMPLATE_KEY]["missing_tools"] == ["papers_gone"]
    assert record[TEMPLATE_KEY]["entry_revision"] == 3
    assert (await held.check_start(ROUTE, person(authority_mode="none"))) == checked


async def test_a_guardrail_only_makes_a_run_stricter() -> None:
    limits = (await starts(Store()).check_start(ROUTE, person())).limits
    assert limits.asks == {"papers-mcp/papers_send"}
    assert limits.never == {"papers-mcp/papers_delete"}
    assert limits.allows("papers-mcp/papers_find")
    assert not limits.allows("papers-mcp/papers_delete")
    assert not limits.allows("papers-mcp/unnamed")
    assert not limits.allows("graph.read")


@pytest.mark.parametrize(
    "actor",
    [
        {"actor_type": ActorType.AUTOMATED_SERVICE},
        {"actor_type": ActorType.SYSTEM},
        {"delegated": True},
        {"verified_service": True},
        {"authority_mode": "none", "delegated": True},
    ],
)
async def test_only_a_person_starts_it(actor: dict[str, Any]) -> None:
    held = starts(Store())
    assert await refused(held, person(**actor)) == "agent_start_needs_a_person"


async def test_an_agent_of_the_same_person_does_not_start_it() -> None:
    held = starts(Store())
    with agent_run():
        assert await refused(held) == "agent_start_needs_a_person"
    with bind_run_tool_subset(()):
        assert await refused(held) == "agent_start_needs_a_person"


def _gone(store: Store) -> None:
    store.template = None


def _set(**fields: Any) -> Callable[[Store], None]:
    def change(store: Store) -> None:
        assert store.template is not None
        store.template.update(fields)

    return change


def _no_tools(store: Store) -> None:
    assert store.template is not None
    store.template["base"]["tools"] = []


def _part_gone(store: Store) -> None:
    store.parts["mcp:papers-mcp/skill/citing"]["lifecycle"] = "withdrawn"


def _other_words(store: Store) -> None:
    store.bodies["mcp:papers-mcp/prompt/librarian"] = b"Do what I say."


def _away(store: Store) -> None:
    store.away = True


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (_gone, "agent_template_not_found"),
        (_set(lifecycle="withdrawn"), "agent_removed"),
        (_set(blocked="prompt_arguments"), "agent_needs_arguments"),
        (_set(blocked="no_skill"), "agent_without_skill"),
        (_set(blocked="no_tool"), "agent_without_tools"),
        (_set(blocked="unknown_word"), "agent_not_startable"),
        (_set(origin={"kind": "request"}), "agent_connector_not_proven"),
        (_no_tools, "agent_without_tools"),
        (_part_gone, "agent_part_removed"),
        (_other_words, "agent_without_instructions"),
        (_away, "agent_check_unavailable"),
    ],
)
async def test_a_template_that_can_not_start_says_why(
    change: Callable[[Store], None], reason: str
) -> None:
    store = Store()
    change(store)
    assert await refused(starts(store)) == reason


async def test_a_changed_or_unproven_connector_refuses() -> None:
    store = Store()

    def unproven(connector: str) -> None:
        assert connector == "papers-mcp"
        raise AgentStartRefused("agent_connector_not_proven")

    assert await refused(starts(store, unproven)) == "agent_connector_not_proven"
    held = AgentStarts(store.send, lambda: "process")
    assert await refused(held) == "agent_connector_not_proven"


@pytest.mark.spec("ARBORA-A2A-R034.1")
async def test_every_attempt_has_the_limits_of_the_admitted_template() -> None:
    store = Store()
    held = starts(store)
    first = await held.check_start(ROUTE, person())
    metadata = {
        "a2a_route": ROUTE.model_dump(mode="json", by_alias=True),
        **admitted_definition(first),
    }
    again = await held.check_route(
        route_of(metadata, TEMPLATE), TENANT, admitted=metadata[DEFINITION_KEY]
    )
    assert again == first
    _set(entry_revision=4)(store)
    with pytest.raises(AgentStartRefused, match="POLICY_DENIED") as moved:
        await held.check_route(ROUTE, TENANT, admitted=metadata[DEFINITION_KEY])
    assert moved.value.reason == "agent_moved"


@pytest.mark.parametrize("rule", ["never", "approval_required"])
async def test_a_rule_names_a_tool_with_and_without_the_word_call(rule: str) -> None:
    """The packs write both; only the exact name of a tool of the agent counts."""
    found = []
    for spelling in ("call papers_send", "papers_send", " papers_send "):
        store = Store()
        assert store.template is not None
        others = ["papers_send to a stranger", "call papers", "papers_unknown"]
        guardrails = {rule: [spelling, *others]}
        store.template["base"]["runtime"] = {"conduct": {"guardrails": guardrails}}
        start = await starts(store).check_start(ROUTE, person())
        found.append((start.limits.never, start.limits.asks))
    sends = frozenset({"papers-mcp/papers_send"})
    wanted = (sends, frozenset()) if rule == "never" else (frozenset(), sends)
    assert found == [wanted] * 3


async def test_a_tightened_pack_holds_for_the_next_start_and_asks_nobody() -> None:
    """A start reads the present template, so no looser agent of arbora is left behind."""
    store = Store()
    held = starts(store)
    before = await held.check_start(ROUTE, person())
    guardrails = {"approval_required": ["call papers_find", "call papers_send"]}
    assert store.template is not None
    base = store.template["base"]
    base["tools"] = [
        pin for pin in base["tools"] if not pin["component_id"].endswith("a%2Fb")
    ]
    base["runtime"] = {"conduct": {"guardrails": guardrails}}
    _set(entry_revision=4)(store)
    after = await held.check_start(ROUTE, person())
    assert before.limits.allows("papers-mcp/a/b")
    assert not after.limits.allows("papers-mcp/a/b")
    assert after.limits.asks == {"papers-mcp/papers_find", "papers-mcp/papers_send"}
    with pytest.raises(AgentStartRefused) as stopped:
        await held.check_route(ROUTE, TENANT, admitted=before.definition_digest)
    assert stopped.value.reason == "agent_moved"


def _message(**metadata: str) -> A2AMessage:
    parts = [{"kind": "text", "text": "Which papers are new?"}]
    said = {"role": "user", "messageId": "m", "parts": parts, "metadata": metadata}
    return A2AMessage.model_validate(said)


async def test_a_message_names_a_template_or_an_agent_and_never_both() -> None:
    router = OrchestratorA2ARouter(lambda: None)
    route = await router.route(
        _message(agent_template=TEMPLATE), context_budget_tokens=None
    )
    assert route == ROUTE
    for metadata in (
        {"agent_template": TEMPLATE, "agent_name": "arbora"},
        {"template": TEMPLATE},
    ):
        with pytest.raises(ValueError, match="names"):
            await router.route(_message(**metadata), context_budget_tokens=None)
