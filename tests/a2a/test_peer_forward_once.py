"""One forwarded message starts at most one run on the peer (ARBORA-A2A-R024)."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from arbora.a2a.application import _unary_response
from arbora.a2a.peer_transport import (
    PEER_CREDENTIAL_UNAVAILABLE,
    PEER_UNREACHABLE,
    A2APeerTransport,
)
from arbora.api.domain.a2a.hub_federation import FederationRefused
from arbora.api.domain.a2a.models import A2ATask, A2ATaskState, A2ATaskStatus
from arbora.api.errors import to_envelope
from arbora.security.operation_result import OpError

pytestmark = pytest.mark.spec("ARBORA-A2A-R024")

PEER = {"endpoint": "https://hub-b.example.org/a2a", "credential_ref": "env://B"}
#: What the peer does with one send, after it took the message or before.
Behaviour = Callable[[httpx.Request], Any]


class Peer(httpx.AsyncBaseTransport):
    """A stand-in peer: it starts one run for each send that reaches it."""

    def __init__(self, *sends: Behaviour) -> None:
        self._sends = list(sends)
        self.attempts: list[tuple[str, str]] = []
        self.runs: list[str] = []
        self.polls: list[str] = []
        self.gone = False

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["method"] != "message/send":
            self.polls.append(body["params"]["id"])
            if self.gone:
                raise httpx.ConnectError("connection refused")
            return _answer(body, {"state": "working"}, id=body["params"]["id"])
        message = body["params"]["message"]
        self.attempts.append((message["messageId"], request.headers["Idempotency-Key"]))
        act = self._sends.pop(0) if self._sends else _reply
        if act not in (_refused, _unknown_name, _no_connection):
            self.runs.append(message["parts"][0]["text"])
        result = act(request)
        return await result if asyncio.iscoroutine(result) else result


def _answer(body: dict[str, Any], status: dict[str, Any], **task: Any) -> Any:
    result = {"kind": "task", "id": "t-1", "status": status} | task
    return httpx.Response(
        200, json={"jsonrpc": "2.0", "id": body["id"], "result": result}
    )


def _reply(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    text = body["params"]["message"]["parts"][0]["text"]
    artifact = {"artifactId": "a", "parts": [{"kind": "text", "text": f"echo:{text}"}]}
    return _answer(body, {"state": "completed"}, artifacts=[artifact])


def _refused(_request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused")


def _unknown_name(_request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("name or service not known")


def _no_connection(_request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectTimeout("no connection")


async def _never(_request: httpx.Request) -> httpx.Response:
    await asyncio.sleep(3600)
    raise AssertionError("unreachable")


def _broken(_request: httpx.Request) -> httpx.Response:
    raise httpx.ReadError("connection reset")


def _garbage(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=b"<html>")


def _status(code: int) -> Behaviour:
    def answer(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(code, content=b"no result")

    return answer


def _empty(request: httpx.Request) -> httpx.Response:
    """The run completed without a text."""
    return _answer(json.loads(request.content), {"state": "completed"})


def _still_working(request: httpx.Request) -> httpx.Response:
    """The peer took the message, and the run outlives the time limit."""
    return _answer(json.loads(request.content), {"state": "working"})


def _error(code: int) -> Behaviour:
    """A JSON-RPC error, which a peer can also send after it started the run."""

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": body["id"],
                "error": {"code": code, "message": "peer says"},
            },
        )

    return answer


#: Long enough for one poll of the client, which comes after two seconds.
ONE_POLL_S = 2.5


def _forward(peer: Peer, *messages: bytes, timeout_s: float = 0.2) -> list[bytes]:
    async def no_sleep(_seconds: float) -> None:
        return None

    transport = A2APeerTransport(
        resolve_credential=lambda _reference, _by: "s3cret",
        inner=peer,
        sleep=no_sleep,
        timeout_s=timeout_s,
    )
    group = messages or (b"m1",)
    ids = [str(uuid.uuid4()) for _message in group]
    return asyncio.run(transport.forward(PEER, group, ids))


@pytest.mark.parametrize(
    "act",
    [
        pytest.param(_never, id="time-out"),
        pytest.param(_still_working, id="still-working"),
        pytest.param(_broken, id="connection-broken"),
        pytest.param(_garbage, id="unreadable"),
        pytest.param(_empty, id="completed-empty"),
        *(pytest.param(_status(code), id=str(code)) for code in (409, 429, 502, 503)),
        *(
            pytest.param(_error(code), id=str(code))
            for code in (-32000, -32602, -32603)
        ),
    ],
)
def test_a_lost_answer_starts_exactly_one_run(act: Behaviour) -> None:
    peer = Peer(act, act, act)
    with pytest.raises(FederationRefused) as caught:
        _forward(peer)
    assert peer.runs == ["m1"]
    [(message_id, key)] = peer.attempts
    assert message_id == key
    assert caught.value.code == "INDETERMINATE"
    assert caught.value.details == {"message_id": message_id, "answered": 0}


@pytest.mark.parametrize("act", [_refused, _unknown_name, _no_connection])
def test_a_message_that_never_reached_the_peer_is_sent_again(act: Behaviour) -> None:
    peer = Peer(act, act)
    assert _forward(peer) == [b"echo:m1"]
    assert peer.runs == ["m1"] and len(peer.attempts) == 3
    # Every attempt carries the one id of the message.
    assert len({value for attempt in peer.attempts for value in attempt}) == 1


def _as_arbora(request: httpx.Request) -> httpx.Response:
    """The answer of an arbora to a new message: a task without artifacts."""
    task = A2ATask(
        id="a2a-" + "0" * 64,
        context_id="a2a-context-" + "0" * 64,
        status=A2ATaskStatus(state=A2ATaskState.SUBMITTED),
    )
    body = _unary_response(task, json.loads(request.content)["id"]).body
    return httpx.Response(200, content=bytes(body))


def test_the_client_reads_the_first_answer_of_an_arbora() -> None:
    peer = Peer(_as_arbora)
    # The peer still works at the time limit; an unreadable task would end the call at once.
    with pytest.raises(FederationRefused) as caught:
        _forward(peer, timeout_s=ONE_POLL_S)
    assert caught.value.code == "INDETERMINATE"
    assert peer.polls and set(peer.polls) == {"a2a-" + "0" * 64}
    answer = json.loads(_as_arbora(httpx.Request("POST", "/", json={"id": 1})).content)
    assert set(answer["result"]) == {"id", "contextId", "kind", "status", "metadata"}
    assert set(answer["result"]["status"]) == {"state"}


def test_a_peer_that_vanishes_after_the_send_is_an_unknown_outcome() -> None:
    """No connection for the reply says nothing about the message that arrived."""
    peer = Peer(_still_working)
    peer.gone = True
    with pytest.raises(FederationRefused) as caught:
        _forward(peer, timeout_s=ONE_POLL_S)
    assert caught.value.code == "INDETERMINATE"
    assert peer.runs == ["m1"] and len(peer.attempts) == 1 and peer.polls


def test_two_messages_have_two_ids() -> None:
    peer = Peer()
    assert _forward(peer, b"m1", b"m2") == [b"echo:m1", b"echo:m2"]
    assert len({message_id for message_id, _key in peer.attempts}) == 2


def test_a_lost_answer_after_a_connection_failure_ends_the_attempts() -> None:
    peer = Peer(_refused, _broken, _reply)
    with pytest.raises(FederationRefused) as caught:
        _forward(peer)
    assert caught.value.code == "INDETERMINATE" and peer.runs == ["m1"]
    assert len({message_id for message_id, _key in peer.attempts}) == 1


def test_a_peer_that_never_connects_is_an_ordinary_failure() -> None:
    peer = Peer(_refused, _refused, _refused)
    with pytest.raises(FederationRefused) as caught:
        _forward(peer)
    assert caught.value.code == PEER_UNREACHABLE
    assert peer.runs == [] and len(peer.attempts) == 3
    status, envelope = to_envelope(
        OpError(caught.value.code, caught.value.details),
        op="a2a.federation.forward",
        request_id="r-1",
        registry_digest="a" * 64,
    )
    # The caller learns that a new attempt is safe, and that it needs a new key.
    assert status == 502 and envelope["error"]["code"] == PEER_UNREACHABLE
    assert "received nothing" in envelope["error"]["message"]
    assert "new idempotency key" in envelope["error"]["message"]


def test_the_log_names_the_failure_and_no_private_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def no_credential(reference: str, _by: Any) -> str:
        raise LookupError(f"{reference} holds nothing")

    with pytest.raises(FederationRefused):
        _forward(Peer(_error(-32602)))
    transport = A2APeerTransport(resolve_credential=no_credential, inner=Peer())
    with pytest.raises(FederationRefused) as caught:
        asyncio.run(transport.forward(PEER, [b"m1"], ["id-1"]))
    assert caught.value.code == PEER_CREDENTIAL_UNAVAILABLE
    assert "refused" in caplog.text and "LookupError" in caplog.text
    for private in ("s3cret", "env://B", "peer says", "m1"):
        assert private not in caplog.text


@pytest.mark.parametrize("act", [_refused, _error(-32602), _broken])
def test_a_group_that_ran_in_part_is_never_an_ordinary_failure(act: Behaviour) -> None:
    """The first message ran, so a caller must not simply send the group again."""
    peer = Peer(_reply, act, act, act)
    with pytest.raises(FederationRefused) as caught:
        _forward(peer, b"m1", b"m2", b"m3")
    assert caught.value.code == "INDETERMINATE"
    assert caught.value.details["answered"] == 1
    assert caught.value.details["message_id"] == peer.attempts[-1][0]
    assert "m3" not in peer.runs and peer.runs.count("m1") == 1


def test_a_task_leaves_absent_fields_out_and_keeps_its_metadata_and_cursors() -> None:
    from arbora.api.domain.a2a.models import A2AListResult, A2ATask

    task = A2ATask.model_validate(
        {
            "id": "a2a-" + "0" * 64,
            "context_id": "a2a-context-" + "0" * 64,
            "status": {"state": "working"},
            "metadata": {"note": None},
        }
    )
    document = task.document()
    assert set(document) == {"id", "contextId", "kind", "status", "metadata"}
    assert document["status"] == {"state": "working"}
    assert document["metadata"] == {"note": None}
    assert A2AListResult(tasks=[task]).document() == {
        "tasks": [document],
        "nextCursor": None,
    }
    page = task.model_copy(update={"transition_history": []}).document()
    assert page["transitionHistory"] == []
    assert page["transitionHistoryNextCursor"] is None
