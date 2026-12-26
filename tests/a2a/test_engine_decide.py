"""The ``ask_decide`` seam of the access questions (ARBORA-A2A-R005.4).

The seam builds the engine ``Decide`` request of one question and checks that the record
answers this request, for this caller. A loopback ``Decide`` answers as the engine does.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Mapping
from typing import Any

import pytest

from arbora.a2a.engine_decide import build_ask_decide, decide_request_for
from arbora.access.credential_reuse_decider import CREDENTIAL_REUSE_KIND
from tests._support import unwrap_decide

SCHEMA = {"schema_version": 1, "body": "pin"}
PRINCIPAL = "service:arbora"


def _principal_ref(principal: str) -> str:
    return "principal:sha256:" + hashlib.sha256(principal.encode()).hexdigest()


class LoopbackEngine:
    """Answers ``Decide`` as the engine families do: a record bound to its request."""

    def __init__(self, answers: Mapping[str, Any], principal: str = PRINCIPAL) -> None:
        self.answers, self.principal = answers, principal
        self.requests: list[dict[str, Any]] = []

    async def __call__(self, method: str, params: dict[str, Any], tenant: str) -> Any:
        assert method == "Decide"
        params = unwrap_decide(params)
        self.requests.append(params)
        kind = params["question"]["kind"]
        return {
            "records": [
                {
                    "record_id": "rec-1",
                    "record_digest": "d" * 64,
                    "caller_principal": _principal_ref(self.principal),
                    "tenant_id": params["tenant_id"],
                    "question": params["question"],
                    "inputs": {"params": params["params"]},
                    "answer": self.answers[kind],
                }
            ]
        }


def _ask(engine: LoopbackEngine) -> Any:
    return build_ask_decide(
        engine,
        graph="g",
        feature_schema=lambda tenant: SCHEMA,
        principal=lambda: PRINCIPAL,
    )


async def _asked(engine: LoopbackEngine) -> Any:
    return await _ask(engine)(CREDENTIAL_REUSE_KIND, QUESTION, "t")


ANSWER = {"type": CREDENTIAL_REUSE_KIND, "value": {"verdict": "admit"}}
QUESTION = {
    "owner": "person:one",
    "agent_id": "agent:a",
    "connector": "mail",
    "provider": "provider:one",
    "scopes": "mail.read",
    "purpose": "read",
}


def test_the_request_carries_policy_schema_option_and_typed_params() -> None:
    asked = decide_request_for(
        CREDENTIAL_REUSE_KIND, QUESTION, "t", graph="g", feature_schema=SCHEMA
    )
    assert asked["question"]["kind"] == CREDENTIAL_REUSE_KIND
    assert asked["policy"] == {"policy": "default"}
    assert asked["feature_schema"] == SCHEMA
    assert [o["option_id"] for o in asked["candidates"]["options"]] == ["admission"]
    assert {p["name"]: p["value"] for p in asked["params"]} == {
        name: {"type": "text", "value": value}
        for name, value in {"graph": "g", **QUESTION}.items()
    }


@pytest.mark.parametrize(
    ("kind", "params"),
    [(CREDENTIAL_REUSE_KIND, {"agent_id": "agent:a"}), ("other", QUESTION)],
)
def test_an_incomplete_or_unknown_question_is_not_asked(
    kind: str, params: dict[str, str]
) -> None:
    with pytest.raises(ValueError):
        decide_request_for(kind, params, "t", graph="g", feature_schema=SCHEMA)


def test_the_record_of_this_caller_is_returned() -> None:
    engine = LoopbackEngine({CREDENTIAL_REUSE_KIND: ANSWER})
    record = asyncio.run(_asked(engine))
    assert record["answer"] == ANSWER
    assert len(engine.requests) == 1


def test_a_record_for_another_caller_is_refused() -> None:
    engine = LoopbackEngine({CREDENTIAL_REUSE_KIND: ANSWER}, principal="service:other")
    with pytest.raises(Exception, match="RECEIPT_MISMATCH"):
        asyncio.run(_asked(engine))
    assert len(engine.requests) == 1


def test_a_missing_schema_pin_asks_nothing() -> None:
    def no_pin(tenant: str) -> Mapping[str, Any]:
        raise RuntimeError("no published pin")

    engine = LoopbackEngine({CREDENTIAL_REUSE_KIND: ANSWER})
    ask = build_ask_decide(
        engine, graph="g", feature_schema=no_pin, principal=lambda: PRINCIPAL
    )

    async def asked() -> Any:
        return await ask(CREDENTIAL_REUSE_KIND, QUESTION, "t")

    with pytest.raises(RuntimeError, match="no published pin"):
        asyncio.run(asked())
    assert engine.requests == []
