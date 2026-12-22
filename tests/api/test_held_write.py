"""What an HTTP caller gets while the engine knows no such action (ARBORA-OPS-R867.12)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_invoke_contract import caller, operation, setup_services
from test_invoke_governance import fleet_decision

from arbora.api.http.app import _outcome_response
from arbora.api.http.held_write import NEXT_STEP
from arbora.api.http.routes import make_endpoint
from arbora.api.invoke import invoke
from arbora.api.invoke.autonomy import Verdict
from arbora.fleet.gateway_ops import annotation_effect

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.12")

READS, WRITES = {"readOnlyHint": True}, {"destructiveHint": False}
CALL = {"subject": "a"}
Send = Callable[..., Any]


class _NoPlans:
    """A plan store that is away."""

    async def _away(self, *_args: Any, **_named: Any) -> Any:
        raise ConnectionError("away")

    issue = validate = consume = _away


def _door(annotations: dict[str, bool], **changes: Any) -> tuple[Send, Any, list[str]]:
    """``fleet.call`` over HTTP on a store in which nothing has ever run."""
    asked: list[str] = []

    async def verdict(name: str, _tenant: str, _irreversible: bool) -> str:
        asked.append(name)
        return Verdict("require_confirmation", "uncalibrated")

    async def decide(_op: Any, _params: Any, _caller: Any) -> Any:
        effect, confirm, _ = annotation_effect(annotations)
        return fleet_decision(effect=effect, confirm=confirm)

    op = operation(id="fleet.call")
    services, runtime, *_ = setup_services(
        op, fleet_effect=decide, autonomy=verdict, **changes
    )

    async def authenticate(_request: Any) -> Any:
        return caller()

    app = FastAPI()
    endpoint = make_endpoint(
        op,
        services=services,
        authenticate=authenticate,
        invoke=invoke,
        response=lambda outcome, op, request_id: _outcome_response(
            outcome, op, digest=services.registry.digest, request_id=request_id
        ),
        generic=True,
    )
    app.add_api_route("/call", endpoint, methods=["POST"])
    client = TestClient(app)

    def send(**headers: str) -> Any:
        keyed = {"Idempotency-Key": "k", **headers}
        return client.post("/call", json=CALL, headers=keyed)

    return send, runtime, asked


def test_a_tool_that_declares_a_read_runs_without_a_question() -> None:
    send, runtime, asked = _door(READS)
    answer = send()
    assert answer.status_code == 200, answer.text
    assert len(runtime.calls) == 1 and asked == []


@pytest.mark.parametrize(
    ("annotations", "effect"), [(WRITES, "write"), ({}, "destructive")]
)
def test_any_other_tool_answers_with_its_plan_and_how_to_send_it_back(
    annotations: dict[str, bool], effect: str
) -> None:
    send, runtime, _ = _door(annotations)
    held = send()
    assert held.status_code == 428 and not runtime.calls
    details = held.json()["error"]["details"]
    assert (details["effect"], details["next_step"]) == (effect, NEXT_STEP)
    # Exactly what the sentence says: the same request, and the header.
    done = send(**{"Arbora-Plan-Ref": details["plan_ref"]})
    assert done.status_code == 200, done.text
    assert len(runtime.calls) == 1


def test_the_plan_of_a_held_write_still_says_why_it_waits() -> None:
    send, _, _ = _door(WRITES)
    details = send().json()["error"]["details"]
    assert details["reason"] == "autonomy_require_confirmation"
    assert (details["cause"], details["hint"]) == (
        "uncalibrated",
        "resubmit_with_plan_ref",
    )


def test_a_plan_that_can_not_be_made_leaves_the_refusal_as_it_is() -> None:
    send, runtime, _ = _door(WRITES, plans=_NoPlans())
    refused = send()
    assert refused.status_code == 428, refused.text
    details = refused.json()["error"]["details"]
    assert "plan_ref" not in details and "next_step" not in details
    assert details["hint"] == "preview_with_require_plan"
    assert not runtime.calls
