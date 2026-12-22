"""Evaluation receipts and their timeline as one served read (ARBORA-OPS-R939)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops import decision_evaluations
from arbora.api.registry import Effect, Registry, Surface
from tests.api.test_invoke_contract import caller, run, setup_services

pytestmark = pytest.mark.spec("ARBORA-OPS-R939")

OP = "decisions.evaluations.read"
RECEIPT = {"receipt_digest": "sha256:" + "a" * 64, "passed": True}


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The operation behind the real invoke pipeline, over a recording engine."""
    sent: list[tuple[str, Any]] = []
    pages: dict[str, Any] = {
        "receipts": {"receipts": [RECEIPT], "next_after": RECEIPT["receipt_digest"]},
        "timeline": {
            "entries": [{"receipt": RECEIPT, "submitted_at_ms": 7}],
            "next_after": None,
        },
    }

    async def engine_send(context: Any, method: str, params: Any) -> Any:
        sent.append((method, params["op"]))
        return pages[params["op"]["op"]]

    monkeypatch.setattr(decision_evaluations, "engine_send", engine_send)
    registry = Registry(decision_evaluations.operations())
    services, runtime = setup_services(registry=registry, effects=None)[:2]

    async def dispatch(op: Any, params: Any, context: Any) -> Any:
        return await decision_evaluations.handle_decision_evaluations_read(
            SimpleNamespace(caller=context.caller), params, op
        )

    runtime.dispatch = dispatch

    def call(params: dict[str, Any], scopes: tuple[str, ...]) -> Any:
        return run(
            services,
            op_id=OP,
            params=params,
            supplied=caller(effective_scopes=frozenset(scopes)),
            surface=Surface.HTTP,
        )

    return SimpleNamespace(call=call, sent=sent, pages=pages, registry=registry)


def test_receipts_and_timeline_are_read_as_the_caller(served: Any) -> None:
    assert served.registry[OP].effect is Effect.READ
    tenant = str(caller().tenant)
    receipts = served.call({"view": "receipts", "limit": 2}, ("admin:decision-eval",))
    assert receipts.code == "OK", receipts
    assert receipts.value["receipts"] == [RECEIPT]
    assert receipts.value["next_after"] == RECEIPT["receipt_digest"]
    timeline = served.call(
        {"view": "timeline", "after": "cursor"}, ("admin:decision-eval",)
    )
    assert timeline.value["entries"][0]["submitted_at_ms"] == 7
    assert served.sent == [
        (
            "DecisionEval",
            {"op": "receipts", "request": {"tenant_id": tenant, "limit": 2}},
        ),
        (
            "DecisionEval",
            {
                "op": "timeline",
                "request": {"tenant_id": tenant, "limit": 50, "after": "cursor"},
            },
        ),
    ]


def test_without_the_scope_the_engine_is_never_asked(served: Any) -> None:
    refused = served.call({"view": "receipts"}, ("kg:read",))
    assert refused.code == "SCOPE_REQUIRED"
    assert served.sent == []


@pytest.mark.parametrize(
    "params",
    [
        {"view": "submit"},
        {"view": "receipts", "op": "submit"},
        {"view": "receipts", "tenant_id": "tenant:two"},
        {"view": "receipts", "limit": 51},
        {},
    ],
)
def test_no_other_action_of_the_method_can_be_named(
    served: Any, params: dict[str, Any]
) -> None:
    refused = served.call(params, ("admin:decision-eval",))
    assert refused.code == "INVALID_ARGUMENT"
    assert served.sent == []


def test_a_malformed_page_is_unavailable_and_never_empty(served: Any) -> None:
    served.pages["receipts"] = {"entries": []}
    refused = served.call({"view": "receipts"}, ("admin:decision-eval",))
    assert refused.code == "UNAVAILABLE"
