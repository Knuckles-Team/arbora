"""One A2A address: its card is true and no method goes past its operation."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from arbora.a2a.methods import CARD_OPERATION, METHODS, OP_INVOKE
from arbora.a2a.service import A2AService
from arbora.api.invoke import pipeline
from arbora.core.a2a_errors import A2ADenied, A2AInvalid, A2ATaskIdInvalid
from arbora.core.settings import RuntimeConfig
from arbora.security.operation_result import OpError
from tests.a2a._door import HEADERS, door, refusal_of
from tests.a2a.test_application import MESSAGE, Authority, Router

TASK = {"id": "a2a-" + "1" * 64}
PUSH = {**TASK, "pushNotificationConfigId": "one"}
URL = {"url": "https://hooks.example.test/a"}
#: One valid call of each method, and the operation that has to answer it.
CALLS: dict[str, tuple[dict[str, Any], str]] = {
    "message/send": ({"message": MESSAGE}, "agents.run"),
    "message/stream": ({"message": MESSAGE}, "agents.run"),
    "tasks/get": (TASK, "agents.tasks.get"),
    "tasks/list": ({}, "agents.tasks.list"),
    "tasks/cancel": (TASK, "agents.tasks.cancel"),
    "tasks/resubscribe": (TASK, "agents.tasks.get"),
    "tasks/pushNotificationConfig/set": (
        {"taskId": TASK["id"], "pushNotificationConfig": URL},
        "agents.tasks.push.set",
    ),
    "tasks/pushNotificationConfig/get": (PUSH, "agents.tasks.push.get"),
    "tasks/pushNotificationConfig/list": (TASK, "agents.tasks.push.list"),
    "tasks/pushNotificationConfig/delete": (PUSH, "agents.tasks.push.stop"),
    "agent/getAuthenticatedExtendedCard": ({}, CARD_OPERATION),
    OP_INVOKE: ({"op": "agents.tasks.list", "params": {}}, "agents.tasks.list"),
}


def _service(**parts: Any) -> A2AService:
    return A2AService(
        authority=Authority(), router=Router(), config=RuntimeConfig(), **parts
    )


def _rpc(client: TestClient, method: str, params: Any, headers: Any = HEADERS) -> Any:
    body = {"jsonrpc": "2.0", "id": "x", "method": method, "params": params}
    return client.post("/a2a", headers=headers, json=body)


@pytest.mark.spec("ARBORA-A2A-R042.2")
def test_each_method_of_the_door_has_a_case_here() -> None:
    """A new method comes with its operation and its case, or this fails."""
    assert set(CALLS) == set(METHODS)


@pytest.mark.spec("ARBORA-A2A-R042.2")
@pytest.mark.parametrize("method", sorted(METHODS))
def test_no_method_goes_past_its_operation(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    """The operation says no, so the door says no: nothing behind it was reached."""
    asked: list[tuple[str, str]] = []

    async def refuse(
        op: str, _params: Any, _caller: Any, surface: Any, **_: Any
    ) -> Any:
        asked.append((op, surface.value))
        return OpError("POLICY_DENIED", {"reason": "not_today"})

    class Closed:
        """A run service that no method may touch without its operation."""

        streaming = SimpleNamespace()
        #: The routes look at its kind when they are made; it can do nothing.
        authority = object()

        def __getattr__(self, name: str) -> Any:
            if name in {"config", "card_metadata"}:
                return getattr(_service(), name)
            raise AssertionError(f"{method} reached {name} past its operation")

    client = TestClient(door(Closed()))
    monkeypatch.setattr(pipeline, "invoke", refuse)
    params, op = CALLS[method]
    response = _rpc(client, method, params)
    assert response.status_code == 403, response.text
    assert refusal_of(response)["details"]["reason"] == "not_today"
    assert asked == [(op, "a2a")]


@pytest.mark.spec("ARBORA-A2A-R042.2")
@pytest.mark.parametrize("method", sorted(METHODS))
def test_a_caller_without_a_token_reaches_no_operation(method: str) -> None:
    response = _rpc(TestClient(door(_service())), method, CALLS[method][0], headers={})
    assert response.status_code == 401
    assert "result" not in response.json()


@pytest.mark.spec("ARBORA-A2A-R042.1")
def test_the_card_names_what_is_served_and_no_agent_in_public() -> None:
    client = TestClient(door(_service()))
    card = client.get("/.well-known/agent-card.json").json()
    assert card["url"].endswith("/a2a")
    assert [skill["id"] for skill in card["skills"]] == ["arbora-delegate"]
    # The protocol's own switches say what the three optional methods do.
    served = card["capabilities"]
    assert not served["streaming"] and not served["pushNotifications"]
    for method in ("message/stream", "tasks/pushNotificationConfig/list"):
        assert _rpc(client, method, CALLS[method][0]).status_code == 503
    for gone in ("/a2a/agent", "/a2a/agent/", "/.well-known/agent.json", "/graph/a2a"):
        assert client.post(gone, headers=HEADERS, json={}).status_code == 404
    for method in ("arbora.plan/confirm", "tasks/fork"):
        assert _rpc(client, method, {}).json()["error"]["code"] == -32601


@pytest.mark.spec("ARBORA-A2A-R042.2")
@pytest.mark.parametrize(
    "method",
    [
        "tasks/cancel",
        "tasks/pushNotificationConfig/set",
        "tasks/pushNotificationConfig/delete",
    ],
)
def test_a_client_of_the_protocol_needs_no_key_for_a_change(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    keys: list[str] = []

    async def seen(*_: Any, idempotency_key: str, **__: Any) -> Any:
        keys.append(idempotency_key)
        return OpError("POLICY_DENIED")

    monkeypatch.setattr(pipeline, "invoke", seen)
    client = TestClient(door(_service()))
    plain = {"Authorization": "Bearer verified"}
    for _ in range(2):
        _rpc(client, method, CALLS[method][0], headers=plain)
    assert all(keys) and len(set(keys)) == 2


@pytest.mark.spec("ARBORA-A2A-R042.2")
@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (A2ADenied("conversation_not_yours"), 403, "POLICY_DENIED"),
        (A2AInvalid("cursor_invalid", field="cursor"), 400, "INVALID_ARGUMENT"),
    ],
)
def test_a_refusal_of_the_run_service_is_no_unknown_outcome(
    error: Any, status: int, code: str
) -> None:
    """A caller reads what was wrong, never that the outcome is not known."""

    class Refusing(Authority):
        async def list(self, **_: Any) -> Any:
            raise error

    service = A2AService(authority=Refusing(), router=Router(), config=RuntimeConfig())
    response = _rpc(TestClient(door(service)), "tasks/list", {})
    assert response.status_code == status
    assert refusal_of(response)["code"] == code
    assert refusal_of(response)["details"]["reason"] == error.reason


@pytest.mark.spec("ARBORA-A2A-R042.2")
@pytest.mark.parametrize("verb", ["get", "list", "set", "delete"])
def test_a_push_method_finds_no_task_under_a_text_that_can_be_no_id(verb: str) -> None:
    class Strict:
        """The authority's own check of a task id, for each push method."""

        def __getattr__(self, _name: str) -> Any:
            def refuse(*_: Any) -> Any:
                raise A2ATaskIdInvalid("A2A task id is invalid")

            return refuse

    method = f"tasks/pushNotificationConfig/{verb}"
    service = _service(push=cast(Any, Strict()))
    response = _rpc(TestClient(door(service)), method, CALLS[method][0])
    assert refusal_of(response)["code"] == "NOT_FOUND", response.text
