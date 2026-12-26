"""Unary A2A transport contracts."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from arbora.a2a.agent_start import AgentStarts
from arbora.a2a.service import A2AService
from arbora.api.domain.a2a.models import (
    A2ARouteDecision,
    A2ATask,
    A2ATaskState,
    A2ATaskStatus,
)
from arbora.core.a2a_errors import A2AIdempotencyConflict
from arbora.core.settings import RuntimeConfig


class Router:
    async def route(self, message: Any, *, context_budget_tokens: int | None) -> Any:
        assert message.task_text() == "do work"
        assert context_budget_tokens is None
        return A2ARouteDecision(agent_name="meristem-expert", selection_mode="test")


class Authority:
    def __init__(self) -> None:
        self.agents = AgentStarts()
        self.task = A2ATask(
            id="a2a-" + "1" * 64,
            context_id="a2a-context-" + "2" * 64,
            status=A2ATaskStatus(state=A2ATaskState("submitted")),
        )

    async def beside_runs(self, _session: Any, work: Any) -> Any:
        return await work()

    async def dispatch(self, **kwargs: Any) -> A2ATask:
        assert kwargs["idempotency_key"] == "send-key"
        return self.task

    async def get(self, task_id: str) -> A2ATask | None:
        return self.task if task_id == self.task.id else None

    async def list(self, **kwargs: Any) -> tuple[list[A2ATask], str | None]:
        return [self.task], "next"

    async def cancel(self, task_id: str) -> A2ATask:
        return self.task.model_copy(
            update={"status": A2ATaskStatus(state=A2ATaskState("canceled"))}
        )


def _client(authority: Authority | None = None) -> TestClient:
    from tests.a2a._door import door

    service = A2AService(
        authority=authority or Authority(), router=Router(), config=RuntimeConfig()
    )
    return TestClient(door(service))


MESSAGE = {
    "role": "user",
    "parts": [{"kind": "text", "text": "do work"}],
    "messageId": "message-1",
}
HEADERS = {"Authorization": "Bearer verified", "Idempotency-Key": "send-key"}


def _post(client: TestClient, method: str, params: Any) -> Any:
    body = {"jsonrpc": "2.0", "id": method, "method": method, "params": params}
    return client.post("/a2a", headers=HEADERS, json=body)


@pytest.mark.spec("ARBORA-A2A-R042.1")
def test_the_public_card_is_read_without_sign_in_and_names_no_agent() -> None:
    client = _client()
    cards = [
        client.get(path)
        for path in ("/.well-known/agent-card.json", "/a2a/.well-known/agent-card.json")
    ]
    assert [card.status_code for card in cards] == [200, 200]
    card = cards[0].json()
    assert card == cards[1].json()
    assert card["url"] == "http://testserver/a2a"
    assert card["capabilities"] == {
        "streaming": False,
        "pushNotifications": False,
        "stateTransitionHistory": False,
        "extensions": [],
    }
    assert card["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"
    assert len(card["skills"]) == 1 and "agent_template" not in str(card)
    assert client.get("/.well-known/agent.json").status_code == 404


@pytest.mark.spec("ARBORA-OPS-R037")
def test_json_rpc_unary_methods_use_typed_shared_contract() -> None:
    authority = Authority()
    client = _client(authority)
    named = {"id": authority.task.id}
    for method, params in (
        ("message/send", {"message": MESSAGE}),
        ("tasks/get", named),
        ("tasks/list", {"limit": 10}),
        ("tasks/cancel", named),
    ):
        response = _post(client, method, params)
        assert response.status_code == 200, response.text
        assert "result" in response.json()


def test_json_rpc_rejects_an_invalid_shape_an_unknown_task_and_method() -> None:
    client = _client()
    invalid = _post(client, "message/send", {"message": {"role": "user", "parts": []}})
    assert (invalid.status_code, invalid.json()["error"]["code"]) == (400, -32602)
    missing = _post(client, "tasks/get", {"id": "a2a-" + "9" * 64})
    assert (missing.status_code, missing.json()["error"]["code"]) == (404, -32001)
    unknown = _post(client, "tasks/unknown", {})
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (404, -32601)


@pytest.mark.spec("ARBORA-A2A-R001.1")
def test_a_stream_without_the_event_log_is_refused_and_starts_nothing() -> None:
    class NoRun(Authority):
        async def dispatch(self, **kwargs: Any) -> A2ATask:
            pytest.fail("a refused stream starts no run")

    client = _client(NoRun())
    named = {"id": Authority().task.id, "afterSeq": 0}
    for method, params in (
        ("tasks/resubscribe", named),
        ("message/stream", {"message": MESSAGE}),
    ):
        refused = _post(client, method, params)
        assert refused.status_code == 503
        details = refused.json()["error"]["data"]["error"]["details"]
        assert details["reason"] == "task_events_unavailable"
    invalid = _post(client, "tasks/resubscribe", {})
    assert (invalid.status_code, invalid.json()["error"]["code"]) == (400, -32602)


def test_a_repeated_key_with_another_message_is_a_conflict() -> None:
    class ConflictAuthority(Authority):
        async def dispatch(self, **kwargs: Any) -> A2ATask:
            raise A2AIdempotencyConflict("idempotency conflict")

    response = _post(_client(ConflictAuthority()), "message/send", {"message": MESSAGE})
    assert response.status_code == 409
    assert response.json()["error"]["data"]["error"]["code"] == "IDEMPOTENCY_CONFLICT"
