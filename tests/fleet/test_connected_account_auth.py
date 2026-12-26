"""The account of a person on the wire: one header, one renewal, and what a 401 means (R059.6, R059.7)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from arbora.access.credential_use import CredentialRefusal, CredentialRefused
from arbora.fleet.account_store import SignInNeeded
from arbora.fleet.child_outcome import CallEvent, CallState, ChildCall
from arbora.fleet.child_payload_bounds import _child_failure_result
from arbora.fleet.connected_account import AccountAuth, SignedIn, sign_in_refusal
from arbora.fleet.remote_oauth_tokens import OAuthProviderError, ProviderUnanswered
from arbora.security.secrets import SecretStoreUnanswered

pytestmark = [
    pytest.mark.spec("ARBORA-IDENTITY-R059.6"),
    pytest.mark.spec("ARBORA-IDENTITY-R059.7"),
]

URL = "https://notes.example/mcp"


def signed_in(name: str) -> SignedIn:
    return SignedIn({"Authorization": f"Bearer {name}"}, f"revision of {name}")


class Server:
    """Takes the tokens in ``good`` and notes what was sent to it."""

    def __init__(self, *good: str) -> None:
        self.good = {f"Bearer {name}" for name in good}
        self.got: list[tuple[str, str]] = []

    def answer(self, request: httpx.Request) -> httpx.Response:
        given = request.headers.get("authorization", "")
        self.got.append((given, request.content.decode()))
        return httpx.Response(200 if given in self.good else 401)


def sent(
    server: Server, renew: Callable[[str], Any], call: ChildCall, *bodies: Any
) -> list[int]:
    """The status of each request of one connection."""

    async def work() -> list[int]:
        async def renewed(revision: str) -> SignedIn:
            return renew(revision)

        auth = AccountAuth("notes", signed_in("old"), renewed, call)
        transport = httpx.MockTransport(server.answer)
        async with httpx.AsyncClient(transport=transport, auth=auth) as client:
            return [(await client.post(URL, json=b)).status_code for b in bodies]

    return asyncio.run(work())


def never(_revision: str) -> SignedIn:
    raise AssertionError("no renewal was needed")


def test_a_good_token_is_sent_with_each_request_and_nothing_is_renewed() -> None:
    server, call = Server("old"), ChildCall()
    assert sent(server, never, call, {"method": "initialize"}, {"n": 1}) == [200, 200]
    assert [given for given, _ in server.got] == ["Bearer old"] * 2
    assert call.sign_in is None


def test_a_refused_token_is_renewed_and_the_same_request_goes_again() -> None:
    server, call, asked = Server("new"), ChildCall(), []

    def renew(revision: str) -> SignedIn:
        asked.append(revision)
        return signed_in("new")

    body = {"method": "tools/call", "params": {"name": "write"}}
    assert sent(server, renew, call, body, body) == [200, 200]
    assert asked == ["revision of old"]
    assert [given for given, _ in server.got] == ["Bearer old"] + ["Bearer new"] * 2
    assert {json.loads(text)["method"] for _, text in server.got} == {"tools/call"}
    assert call.sign_in is None


def test_a_server_that_refuses_the_new_token_too_is_asked_twice_and_no_more() -> None:
    server, call = Server(), ChildCall()
    assert sent(
        server, lambda _r: signed_in("new"), call, {"method": "initialize"}
    ) == [401]
    assert len(server.got) == 2 and isinstance(call.sign_in, SignInNeeded)


@pytest.mark.parametrize(
    ("why", "code"),
    [
        (SignInNeeded("notes"), "INTERACTION_REQUIRED"),
        (ProviderUnanswered("silent"), "PROVIDER_UNAVAILABLE"),
        (SecretStoreUnanswered("silent"), "PROVIDER_UNAVAILABLE"),
        (
            CredentialRefused(CredentialRefusal.INTERACTION_REQUIRED),
            "INTERACTION_REQUIRED",
        ),
        (
            CredentialRefused(CredentialRefusal.PROVIDER_UNAVAILABLE),
            "PROVIDER_UNAVAILABLE",
        ),
        (OAuthProviderError("off"), "PERMISSION_DENIED"),
    ],
)
def test_a_renewal_that_gives_no_token_is_the_answer_of_the_call(
    why: Exception, code: str
) -> None:
    server, call = Server(), ChildCall()

    def renew(_revision: str) -> SignedIn:
        raise why

    call.fire(CallEvent.SEND)
    assert sent(server, renew, call, {"method": "tools/call"}) == [401]
    assert len(server.got) == 1
    lost = httpx.ReadError("closed")
    result = _child_failure_result("notes", "write", lost, call=call)
    said = result.structured_content["error"]
    assert said["code"] == code and "nothing was done" in said["message"]


@pytest.mark.parametrize("method", ["tools/list", "notifications/initialized", ""])
def test_after_the_call_was_sent_another_request_says_nothing_about_it(
    method: str,
) -> None:
    """The call may have run, so it must not be told as one that did not."""
    call = ChildCall()
    call.fire(CallEvent.SEND)
    sent(Server(), lambda _r: signed_in("new"), call, {"method": method})
    assert call.sign_in is None
    result = _child_failure_result("notes", "write", httpx.ReadError("x"), call=call)
    assert result.structured_content["error"]["code"] == "INDETERMINATE"


def test_a_refusal_before_the_call_says_nothing_about_a_lost_answer() -> None:
    """The server lost the account of one request; then the call went out and was cut."""
    call = ChildCall()
    sent(Server(), lambda _r: signed_in("new"), call, {"method": "tools/list"})
    assert isinstance(call.sign_in, SignInNeeded)
    call.send(SimpleNamespace(annotations=None))
    result = _child_failure_result("notes", "write", httpx.ReadError("x"), call=call)
    assert result.structured_content["error"]["code"] == "INDETERMINATE"
    assert call.state is CallState.UNKNOWN


def test_a_refusal_of_the_call_itself_is_its_answer() -> None:
    call = ChildCall()
    call.send(SimpleNamespace(annotations=None))
    sent(Server(), lambda _r: signed_in("new"), call, {"method": "tools/call"})
    assert call.state is CallState.ANSWERED
    assert call.failed("notes", [httpx.ReadError("x")]) is False
    assert call.state is CallState.ANSWERED


def test_other_failures_are_no_missing_sign_in() -> None:
    assert sign_in_refusal("notes", RuntimeError("x")) is None
    assert sign_in_refusal("notes", PermissionError("x")) is None


def test_the_token_is_in_no_text_of_the_object() -> None:
    assert "old" not in repr(signed_in("old"))
