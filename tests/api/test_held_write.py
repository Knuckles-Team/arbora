"""What an HTTP caller gets while the engine knows no such action (ARBORA-OPS-R867.12)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_invoke_contract import caller, engine_gate, operation, setup_services
from test_invoke_governance import fleet_decision

from arbora.api.http.app import _outcome_response
from arbora.api.http.held_write import DEFAULT_LIMIT, NEXT_STEP, OpenPlans
from arbora.api.http.routes import make_endpoint
from arbora.api.invoke import OpResult, invoke
from arbora.api.invoke.autonomy import Verdict, require_autonomy_clearance
from arbora.api.invoke.pipeline_authority import _plan_gated
from arbora.api.invoke.plan import PLAN_TTL_MS
from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Effect
from arbora.core.settings import RuntimeConfig
from arbora.fleet.gateway_ops import annotation_effect

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.12")

READS, WRITES = {"readOnlyHint": True}, {"destructiveHint": False}
CALL = {"subject": "a"}
Send = Callable[..., Any]
#: The places of one caller in these tests, unless a test says otherwise.
LIMIT = 32


class _NoPlans:
    """A plan store that is away."""

    async def _away(self, *_args: Any, **_named: Any) -> Any:
        raise ConnectionError("away")

    issue = validate = consume = _away


def _door(
    annotations: dict[str, bool], limit: int = LIMIT, **changes: Any
) -> tuple[Send, Any, list[str]]:
    """``fleet.call`` over HTTP on a store in which nothing has ever run."""
    asked: list[str] = []

    async def verdict(name: str, _tenant: str, _irreversible: bool) -> str:
        asked.append(name)
        return Verdict("require_confirmation", "uncalibrated")

    async def decide(_op: Any, _params: Any, _caller: Any) -> Any:
        effect, confirm, _ = annotation_effect(annotations)
        return fleet_decision(effect=effect, confirm=confirm)

    op = operation(id=changes.pop("op_id", "fleet.call"))
    changes.setdefault("gate_reader", engine_gate)
    services, runtime, _, _, leases = setup_services(
        op, fleet_effect=decide, autonomy=verdict, **changes
    )
    runtime.leases = leases

    async def authenticate(request: Any) -> Any:
        return caller(principal=request.headers.get("x-who", "person:one"))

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
        open_plans=OpenPlans(limit=limit),
    )
    app.add_api_route("/call", endpoint, methods=["POST"])
    client = TestClient(app)

    def send(body: Any = CALL, **headers: str) -> Any:
        keyed = {"Idempotency-Key": "k", **headers}
        return client.post("/call", json=body, headers=keyed)

    return send, runtime, asked


def test_a_number_that_json_cannot_carry_is_answered_as_null() -> None:
    """The operation ran, so its answer has to arrive."""
    value = {"rate": float("nan"), "limits": [float("inf"), 1.5], "steps": 2}
    op = SimpleNamespace(id="x")
    reply = _outcome_response(
        SimpleNamespace(value=value), op, digest="d", request_id="r"
    )
    assert json.loads(bytes(reply.body))["result"] == {
        "rate": None,
        "limits": [None, 1.5],
        "steps": 2,
    }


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


def test_a_refusal_without_a_plan_names_the_call_that_makes_one() -> None:
    send, runtime, _ = _door(WRITES, plans=_NoPlans())
    refused = send()
    assert refused.status_code == 428, refused.text
    details = refused.json()["error"]["details"]
    assert "plan_ref" not in details
    assert "require_plan set to true" in details["next_step"]
    assert details["hint"] == "preview_with_require_plan"
    assert not runtime.calls


def _open(runtime: Any) -> int:
    """How many plans the store holds; an approval item is no plan."""
    rows = runtime.leases.rows.values()
    return sum(row["kind"] == "fixture.plan" for row in rows)


def _plan(answer: Any) -> dict[str, str]:
    return {"Arbora-Plan-Ref": answer.json()["error"]["details"]["plan_ref"]}


def test_a_client_that_keeps_trying_gets_the_same_open_plan() -> None:
    send, runtime, _ = _door(WRITES)
    plans = [_plan(send()) for _ in range(5)]
    assert plans == [plans[0]] * 5 and _open(runtime) == 1
    other = [_plan(send({"subject": "b"})), _plan(send(**{"x-who": "person:two"}))]
    other.append(_plan(send(**{"Idempotency-Key": "k2"})))
    assert plans[0] not in other and _open(runtime) == 4


async def _nobody_is_asked(_op_id: str, _tenant: str) -> dict[str, str]:
    """The stored rule: this action needs no approval."""
    return {"gate": "none"}


def _key(number: int) -> dict[str, str]:
    return {"Idempotency-Key": f"k{number}"}


def test_the_oldest_plan_makes_room_when_nobody_is_asked_about_it() -> None:
    send, runtime, _ = _door(
        WRITES, gate_reader=_nobody_is_asked, op_id="example.write"
    )
    first, second = _plan(send(**_key(0))), _plan(send(**_key(1)))
    for number in range(2, LIMIT + 1):
        assert _plan(send(**_key(number)))
    assert _plan(send(**_key(1))) == second
    assert _plan(send(**{"x-who": "person:two"}))
    # The forgotten plan still confirms its own call.
    done = send(**_key(0), **first)
    assert done.status_code == 200, done.text
    assert len(runtime.calls) == 1


def test_a_plan_that_waits_for_a_person_makes_no_room() -> None:
    send, runtime, _ = _door(WRITES, limit=3)
    runtime.leases.auto_approve = False
    asked = [_plan(send(**_key(number))) for number in range(3)]
    details = send(**_key(3)).json()["error"]["details"]
    assert "plan_ref" not in details
    assert "require_plan set to true" in details["next_step"]
    assert [_plan(send(**_key(number))) for number in range(3)] == asked
    # Exactly what the sentence says makes a plan.
    named = {**CALL, "require_plan": True}
    assert _plan(send(named, **_key(3)))
    assert _plan(send(**{"x-who": "person:two"}))


def test_the_questions_of_many_runs_at_once_can_all_be_answered() -> None:
    """16 runs with 3 questions each, all of one person."""
    runs, questions = 16, 3
    assert RuntimeConfig().open_plans_per_person == DEFAULT_LIMIT
    send, runtime, _ = _door(WRITES, limit=DEFAULT_LIMIT)
    runtime.leases.auto_approve = False
    asked = {
        number: _plan(send({"subject": f"s{number}"}, **_key(number)))
        for number in range(runs * questions)
    }
    assert len({plan["Arbora-Plan-Ref"] for plan in asked.values()}) == 48
    for number, plan in asked.items():
        item = approval_id_for(plan["Arbora-Plan-Ref"])
        runtime.leases.rows[item]["status"] = "consumed"
        done = send({"subject": f"s{number}"}, **_key(number), **plan)
        assert done.status_code == 200, done.text
    assert len(runtime.calls) == 48


def test_the_deployment_sets_the_number_of_places(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = SimpleNamespace(config=RuntimeConfig())
    monkeypatch.setenv("OPEN_PLANS_PER_PERSON", "16")
    assert OpenPlans.by_setting(host)._limit == 16
    assert OpenPlans.by_setting(None)._limit == DEFAULT_LIMIT
    monkeypatch.setenv("OPEN_PLANS_PER_PERSON", "1000000")
    assert OpenPlans.by_setting(host)._limit == 4_096
    monkeypatch.setenv("OPEN_PLANS_PER_PERSON", "0")
    assert OpenPlans.by_setting(host)._limit == 16


def test_confirmed_calls_use_no_place_of_the_open_ones() -> None:
    """A person who confirms each call can make as many as they want."""
    send, runtime, _ = _door(WRITES)
    first = _plan(send(**{"Idempotency-Key": "k0"}))
    for number in range(2 * LIMIT + 3):
        key = {"Idempotency-Key": f"k{number}"}
        assert send(**key, **_plan(send(**key))).status_code == 200
        assert len(runtime.calls) == number + 1
    # The oldest used plans are forgotten: a repeat gets a new one, never none.
    assert _plan(send(**{"Idempotency-Key": "k0"})) != first


_HOLDABLE = [op for op in get_registry() if op.effect is not Effect.READ]


@pytest.mark.parametrize("op", _HOLDABLE, ids=lambda op: op.id)
async def test_every_operation_that_can_be_held_names_the_way_to_its_plan(
    op: Any,
) -> None:
    async def verdict(_name: str, _tenant: str, _irreversible: bool) -> str:
        return Verdict("require_confirmation", "uncalibrated")

    refused = await require_autonomy_clearance(
        verdict,
        op_id=op.id,
        tenant="t",
        is_read=False,
        plan_approved=False,
        irreversible=op.effect is Effect.DESTRUCTIVE,
    )
    answer = _outcome_response(refused, op, digest="d", request_id="r")
    assert answer.status_code == 428
    details = json.loads(bytes(answer.body))["error"]["details"]
    assert "require_plan set to true" in details["next_step"]
    # That call is a planned one for every operation, whatever its own rule says.
    assert _plan_gated(op, False, True)


def test_a_plan_comes_back_only_for_its_own_call_and_caller() -> None:
    send, runtime, _ = _door(WRITES)
    plan = _plan(send())
    for refused in (
        send({"subject": "b"}, **plan),
        send(**plan, **{"x-who": "person:two"}),
    ):
        assert refused.status_code >= 400, refused.text
    assert not runtime.calls
    # The refused attempts cost nothing: the plan still runs its own call, once.
    done = send(**plan)
    assert done.status_code == 200, done.text
    assert send({"subject": "b"}, **plan).status_code >= 400
    assert len(runtime.calls) == 1


def test_a_plan_that_came_back_runs_its_call_once() -> None:
    send, runtime, _ = _door(WRITES)
    plan = _plan(send())
    assert send(**plan).status_code == send(**plan).status_code == 200
    # The same request without the header names the used plan, not a new one.
    assert _plan(send()) == plan
    assert send(**_plan(send())).status_code == 200
    assert len(runtime.calls) == 1


def test_a_plan_that_waits_for_an_approver_stays_held() -> None:
    send, runtime, _ = _door({})
    runtime.leases.auto_approve = False
    plan = _plan(send())
    waits = send(**plan)
    assert waits.status_code >= 400 and not runtime.calls
    assert waits.json()["error"]["code"] == "APPROVAL_REQUIRED", waits.text


def test_a_plan_is_not_handed_out_after_its_time() -> None:
    now = [0.0]
    open_plans = OpenPlans(lambda: now[0])
    made: list[int] = []

    async def preview() -> Any:
        made.append(len(made))
        details = {"plan_ref": f"p{len(made)}"}
        return OpResult(code="CONFIRMATION_REQUIRED", details=details)

    def ref() -> str:
        plan = asyncio.run(open_plans.plan_for(("t", "p"), "r", preview))
        assert plan is not None
        return str(plan.details["plan_ref"])

    assert [ref(), ref()] == ["p1", "p1"]
    now[0] = PLAN_TTL_MS / 1000 - 60
    assert ref() == "p2"
    open_plans.came_back(("t", "p"), "r", "another")
    assert ref() == "p2"
    open_plans.came_back(("t", "p"), "r", "p2")
    assert ref() == "p3"


@pytest.mark.parametrize(
    ("requests", "plans"),
    [([f"r{number}" for number in range(40)], LIMIT), (["r"] * 10, 1)],
)
def test_requests_that_arrive_together_keep_the_limit(
    requests: list[str], plans: int
) -> None:
    open_plans, made = OpenPlans(limit=LIMIT), 0

    async def preview() -> Any:
        nonlocal made
        made += 1
        details = {"plan_ref": f"p{made}", "asks_a_person": True}
        await asyncio.sleep(0.01)
        return OpResult(code="CONFIRMATION_REQUIRED", details=details)

    async def together() -> list[Any]:
        asked = [open_plans.plan_for(("t", "p"), name, preview) for name in requests]
        half = len(asked) // 2
        other = open_plans.plan_for(("t", "q"), "r", preview)
        await asyncio.gather(*asked[:half], other, *asked[half:])
        # What was made together is remembered afterwards too.
        again = [open_plans.plan_for(("t", "p"), name, preview) for name in requests]
        return list(await asyncio.gather(*again))

    answers = asyncio.run(together())
    refs = {answer.details["plan_ref"] for answer in answers if answer is not None}
    assert len(refs) == plans and made == plans + 1


def test_a_plan_that_can_not_be_made_gives_its_place_back() -> None:
    open_plans, made = OpenPlans(limit=LIMIT), 0

    async def fails() -> Any:
        nonlocal made
        made += 1
        await asyncio.sleep(0)
        raise ConnectionError("away")

    async def tries() -> None:
        for _ in range(LIMIT + 1):
            with pytest.raises(ConnectionError):
                await open_plans.plan_for(("t", "p"), f"r{made}", fails)

    asyncio.run(tries())
    assert made == LIMIT + 1


def test_a_plan_that_ended_keeps_its_place_until_its_time_is_over() -> None:
    now, made = [0.0], 0
    open_plans = OpenPlans(lambda: now[0], limit=LIMIT)

    async def preview() -> Any:
        nonlocal made
        made += 1
        details = {"plan_ref": f"p{made}", "asks_a_person": True}
        return OpResult(code="CONFIRMATION_REQUIRED", details=details)

    def ask() -> Any:
        return asyncio.run(open_plans.plan_for(("t", "p"), "r", preview))

    for number in range(LIMIT):
        assert ask().details["plan_ref"] == f"p{number + 1}"
        open_plans.came_back(("t", "p"), "r", f"p{number + 1}")
    assert ask() is None and made == LIMIT
    now[0] = PLAN_TTL_MS / 1000
    assert ask() is not None


def test_a_reference_that_arbora_never_gave_frees_no_place() -> None:
    send, runtime, _ = _door(WRITES)
    plan = _plan(send())
    for _ in range(3):
        unknown = send(**{"Arbora-Plan-Ref": "arbora_plan:" + "0" * 48})
        assert unknown.status_code >= 400, unknown.text
        assert _plan(send()) == plan
    assert _open(runtime) == 1


def test_the_answer_with_the_plan_repeats_no_argument() -> None:
    send, _, _ = _door(WRITES)
    assert "made-up-value" not in send({"subject": "made-up-value"}).text
