"""Inbound tasks route through the engine ``A2aRoute`` decision (ARBORA-A2A-R023, R016.5)."""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any

import pytest

from arbora.a2a.routing import A2AAssemblyUnavailable, OrchestratorA2ARouter
from arbora.api.domain.a2a.models import A2AMessage, A2ATextPart

PRINCIPAL = "principal:sha256:" + hashlib.sha256(b"person:one").hexdigest()


def _message(**metadata: Any) -> A2AMessage:
    return A2AMessage(
        role="user",
        parts=[A2ATextPart(text="go")],
        message_id="m-1",
        metadata=metadata,
    )


class Engine:
    """A loopback ``Decide``: names the requested graph if known, else abstains."""

    def __init__(self, known: dict[str, dict[str, Any]]) -> None:
        self.known = known
        self.sent: list[dict[str, Any]] = []

    def outcome(self, wanted: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """The sealed outcome and typed answer of one routed request."""
        if wanted not in self.known:
            # ``StatisticalOutcome::Abstained`` with the family's registered code.
            return {
                "outcome": "abstained",
                "reasons": [
                    {
                        "reason": "family",
                        "family": "a2a_route",
                        "code": "A2A_GRAPH_UNKNOWN",
                        "detail": "no visible published agent graph",
                    }
                ],
            }, None
        # ``StatisticalOutcome::Advisory`` as the engine seals it.
        advisory = {
            "outcome": "advisory",
            "calibrated": False,
            "ranked_total": 1,
            "scores": [{"option_id": wanted}],
        }
        typed = {
            "type": "a2a_route",
            "value": {"graph_id": wanted, **self.known[wanted]},
        }
        return advisory, typed if self.known[wanted] else None

    async def __call__(self, body: dict[str, Any]) -> Any:
        self.sent.append(body)
        wanted = next(
            p["value"]["value"]
            for p in body["params"]
            if p["name"] == "a2a.requested_graph_id"
        )
        outcome, answer = self.outcome(wanted)
        return {
            "records": [
                {
                    "record_id": f"record:route:{wanted}",
                    "record_digest": "sha256:" + "cd" * 32,
                    "caller_principal": PRINCIPAL,
                    "tenant_id": body["tenant_id"],
                    "question": body["question"],
                    "inputs": {"params": body["params"]},
                    "outcome": outcome,
                    **({"answer": answer} if answer else {}),
                }
            ]
        }


def _router(engine: Engine) -> OrchestratorA2ARouter:
    return OrchestratorA2ARouter(
        lambda: None,
        decide=engine,
        feature_schema=lambda tenant: {},
        tenant=lambda: "tenant:one",
        principal=lambda: "person:one",
    )


@pytest.mark.spec("ARBORA-A2A-R002")
@pytest.mark.spec("ARBORA-A2A-R023")
def test_task_routes_through_a2a_route_decision() -> None:
    engine = Engine({"graph:known": {"model_profile_ref": "p", "task_class": "c"}})
    router = _router(engine)
    routed = asyncio.run(
        router.route(_message(agent_name="graph:known"), context_budget_tokens=None)
    )
    assert routed.agent_name == "graph:known"
    assert routed.decision_record_ref == "record:route:graph:known"
    assert [body["question"]["kind"] for body in engine.sent] == ["a2a_route"]
    # The family reads published agent cards, never caller-declared options.
    assert engine.sent[0]["candidates"] == {
        "source": "agent_library",
        "scope": {"kinds": ["a2a_agent_card"], "classification_under": None},
    }
    with pytest.raises(A2AAssemblyUnavailable) as unknown:
        asyncio.run(
            router.route(_message(agent_name="graph:other"), context_budget_tokens=None)
        )
    assert unknown.value.reason == "A2A_GRAPH_UNKNOWN"
    # No agent name: the fleet default agent, and no decision call.
    engine.sent.clear()
    default = asyncio.run(router.route(_message(), context_budget_tokens=None))
    assert default.selection_mode == "default-agent" and engine.sent == []


@pytest.mark.spec("ARBORA-A2A-R023")
def test_an_unanswered_route_decision_routes_nothing() -> None:
    async def down(body: dict[str, Any]) -> Any:
        raise ConnectionError("down")

    down_engine: Any = down
    with pytest.raises(A2AAssemblyUnavailable) as refused:
        asyncio.run(
            _router(down_engine).route(
                _message(agent_name="g"), context_budget_tokens=None
            )
        )
    assert refused.value.reason == "A2A_ROUTE_UNAVAILABLE"


@pytest.mark.spec("ARBORA-A2A-R016.5")
def test_route_decision_carries_model_profile_and_task_class() -> None:
    engine = Engine(
        {"g": {"model_profile_ref": "profile:one", "task_class": "task:chat"}}
    )
    routed = asyncio.run(
        _router(engine).route(_message(agent_name="g"), context_budget_tokens=4_096)
    )
    assert (routed.model_profile_ref, routed.task_class) == ("profile:one", "task:chat")
    # A record without either leaves them unset; admission then refuses (R017.5).
    bare = Engine({"g": {}})
    routed = asyncio.run(
        _router(bare).route(_message(agent_name="g"), context_budget_tokens=4_096)
    )
    assert (routed.model_profile_ref, routed.task_class) == (None, None)


@pytest.mark.spec("ARBORA-A2A-R023")
def test_an_abstention_is_read_from_the_family_reason_code_only() -> None:
    """A code in free text is not an abstention; only ``reasons[].code`` is."""

    class Odd(Engine):
        async def __call__(self, body: dict[str, Any]) -> Any:
            batch = await super().__call__(body)
            batch["records"][0]["outcome"] = {
                "outcome": "abstained",
                "reasons": [{"reason": "insufficient_confidence"}],
            }
            batch["records"][0]["inputs"]["note"] = "A2A_GRAPH_UNKNOWN"
            return batch

    with pytest.raises(A2AAssemblyUnavailable) as refused:
        asyncio.run(
            _router(Odd({})).route(_message(agent_name="g"), context_budget_tokens=None)
        )
    assert refused.value.reason == "A2A_ROUTE_UNAVAILABLE"


@pytest.mark.spec("ARBORA-A2A-R017.1")
def test_route_decision_carries_the_library_tool_refs_as_candidates() -> None:
    known = {
        "model_profile_ref": "profile:one",
        "task_class": "task:chat",
        "tool_refs": ["tool:search", "tool:read"],
    }
    routed = asyncio.run(
        _router(Engine({"g": known})).route(
            _message(agent_name="g"), context_budget_tokens=4_096
        )
    )
    assert routed.tool_refs == ("tool:search", "tool:read")
    # A malformed, duplicated or oversized list reads as absent, never as a subset.
    for bad in (["tool:a", "tool:a"], ["", "x"], [1], "tool:a", ["t"] * 65):
        odd = Engine({"g": {**known, "tool_refs": bad}})
        routed = asyncio.run(
            _router(odd).route(_message(agent_name="g"), context_budget_tokens=4_096)
        )
        assert routed.tool_refs == ()
    # An engine that seals no refs (the pinned release) leaves the field empty.
    bare = {k: v for k, v in known.items() if k != "tool_refs"}
    routed = asyncio.run(
        _router(Engine({"g": bare})).route(
            _message(agent_name="g"), context_budget_tokens=4_096
        )
    )
    assert routed.tool_refs == ()


@pytest.mark.spec("ARBORA-OPS-R958.1")
@pytest.mark.parametrize("key", ["agentName", "agentId", "agent", "agent_id"])
@pytest.mark.parametrize("named", [{}, {"agent_name": "researcher"}])
async def test_an_agent_named_under_another_key_never_becomes_another_agent(
    key: str, named: dict[str, str]
) -> None:
    """Only ``agent_name`` is read; ignoring the others would run another agent."""
    from types import SimpleNamespace

    from arbora.api.invoke.pipeline import OperationRefused
    from arbora.api.ops.agents import _checked_agent

    metadata = {**named, key: "knowledge-curator"}
    with pytest.raises(ValueError, match="agent_name"):
        await OrchestratorA2ARouter(lambda: None).route(
            _message(**metadata), context_budget_tokens=None
        )
    # The service has no agents, so a check that was reached would fail otherwise.
    with pytest.raises(OperationRefused) as refused:
        await _checked_agent(SimpleNamespace(), SimpleNamespace(), metadata)
    assert refused.value.code == "INVALID_ARGUMENT"


@pytest.mark.spec("ARBORA-OPS-R958.1")
@pytest.mark.parametrize("key", ["agentName", "agentId", "agent", "agent_id"])
def test_the_same_agent_under_both_keys_is_accepted(key: str) -> None:
    from arbora.core.agent_names import named_agent

    assert named_agent({"agent_name": "researcher", key: "researcher"}) == "researcher"
