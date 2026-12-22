"""A waiting ``message/send`` without a reviewer is refused (ARBORA-A2A-R022.3)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from arbora.a2a.application import create_a2a_application
from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.a2a.held_output_source import HeldOutputSource
from arbora.a2a.service import A2AService
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import RunOriginRegistry
from tests.a2a._service_support import HEADERS, CapabilityRouter, RecordingAuthority
from tests.a2a.test_application import Authenticator

pytestmark = pytest.mark.spec("ARBORA-A2A-R022.3")


class _Authority(RecordingAuthority):
    def __init__(self, reviews_output: bool) -> None:
        super().__init__()
        self.reviews_output = reviews_output


def _app(authority: Any, *, chain: bool = True) -> TestClient:
    return TestClient(
        create_a2a_application(
            service=A2AService(
                authority=authority, router=CapabilityRouter(), config=RuntimeConfig()
            ),
            authenticator=Authenticator(),
            approvals=SimpleNamespace(held_items=None) if chain else None,  # type: ignore[arg-type]
        )
    )


def _send(client: TestClient, **params: Any) -> Any:
    message = {
        "role": "user",
        "parts": params.pop("parts", [{"kind": "text", "text": "do work"}]),
        "messageId": "message-1",
    }
    return client.post(
        "/a2a",
        headers=HEADERS,
        json={
            "jsonrpc": "2.0",
            "id": "s",
            "method": "message/send",
            "params": {"message": message, **params},
        },
    )


@pytest.mark.parametrize("configuration", [None, {}, {"blocking": True}])
def test_a_send_that_waits_is_refused_before_admission(configuration: Any) -> None:
    authority = _Authority(reviews_output=False)
    params = {} if configuration is None else {"configuration": configuration}
    response = _send(_app(authority), **params)
    assert response.status_code == 501
    error = response.json()["error"]
    assert error["code"] == -32004
    assert error["data"] == {"reason": "OUTPUT_REVIEW_UNAVAILABLE"}
    assert "message/stream" in error["message"]
    assert authority.dispatched == []


def test_a_send_that_does_not_wait_is_admitted() -> None:
    authority = _Authority(reviews_output=False)
    body = _send(_app(authority), configuration={"blocking": False}).json()
    assert body["result"]["status"]["state"] == "submitted"
    assert [call["blocking"] for call in authority.dispatched] == [False]


def test_a_tool_task_reaches_its_own_admission() -> None:
    call = {"toolTask": {"operation": "op.one", "parameters": {}}}
    response = _send(
        _app(_Authority(reviews_output=False)), parts=[{"kind": "data", "data": call}]
    )
    assert "OUTPUT_REVIEW_UNAVAILABLE" not in response.text


@pytest.mark.parametrize(("reviews", "chain"), [(True, True), (False, False)])
def test_a_host_that_can_answer_admits_the_send(reviews: bool, chain: bool) -> None:
    authority = _Authority(reviews_output=reviews)
    assert "result" in _send(_app(authority, chain=chain)).json()
    assert len(authority.dispatched) == 1


@pytest.mark.parametrize("reviews", [True, False])
def test_the_card_promises_only_what_is_served(reviews: bool) -> None:
    client = _app(_Authority(reviews_output=reviews))
    card = client.get("/.well-known/agent-card.json", headers=HEADERS).json()
    [skill] = card["skills"]
    assert ("message/stream" in skill["description"]) is not reviews
    assert ("unary" in skill["tags"]) is reviews


def test_the_authority_reviews_only_with_a_critic_and_an_engine_sender() -> None:
    async def seam(*_args: Any) -> None:
        return None

    authority = WorkItemA2AAuthority(
        lambda: None, origins=RunOriginRegistry(), config=RuntimeConfig()
    )
    assert authority.reviews_output is False
    authority.held_output_source = HeldOutputSource(seam, seam)  # type: ignore[arg-type]
    assert authority.reviews_output is False
    authority.held_output_source = HeldOutputSource(seam, seam, seam)  # type: ignore[arg-type]
    assert authority.reviews_output is True
