"""A notification carries the receiver's own token and never a secret of arbora.

``POST /a2a`` with ``tasks/pushNotificationConfig/set`` (ARBORA-A2A-R013.6). The process
holds a secret in its environment; a receiver that records what arrives stands for the
address of the caller.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from typing import Any

import pytest

from arbora.a2a.push import PushDeliveryService
from arbora.security import session as session_module
from tests.a2a._door import refusal_of
from tests.a2a._push_support import ITEM_ID, TASK_ID, Place, Target, seed_task, world
from tests.a2a.test_push_delivery_served import BAD, GOOD, _client, _set

pytestmark = pytest.mark.spec("ARBORA-A2A-R013.6")

NAME = "SOME_SERVICE_PASSWORD"
VALUE = "value-of-the-process"
OWN = "receivers-own-token"
REFUSED = "PUSH_TOKEN_REFERENCE_REFUSED"
REFERENCES = (f"env://{NAME}", "openbao://kv/apps/arbora#KEY", "vault:apps/x", "", 7)


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv(NAME, VALUE)
    made = world(post=Target(200))
    seed_task(made)
    return made


def _targets(host: Any) -> list[dict[str, Any]]:
    return host.items.rows[ITEM_ID]["metadata"].get("a2a_push_targets", [])


def _shown(answer: Any) -> dict[str, Any]:
    """What the owner reads of the address that was set."""
    shown: dict[str, Any] = answer.json()["result"]["pushNotificationConfig"]
    return shown


def _finish(host: Any) -> list[tuple[str, str]]:
    host.items.rows[ITEM_ID]["status"] = "succeeded"

    async def go() -> list[tuple[str, str]]:
        session_module._current.set(host.who)
        await host.authority.runs._publish(
            ITEM_ID,
            None,
            task_id=TASK_ID,
            context_id="ctx",
            kind="status-update",
            state="completed",
            final=True,
        )
        return await host.worker.run_once((host.who,))

    return asyncio.run(go())


@pytest.mark.parametrize("reference", REFERENCES)
def test_a_caller_names_no_secret_of_the_installation(
    host: Any, reference: Any
) -> None:
    said = _set(_client(host), GOOD, tokenRef=reference)
    assert said.status_code == 400
    assert refusal_of(said)["details"]["reason"] == REFUSED
    assert _targets(host) == [] and _finish(host) == []


def test_a_stored_reference_is_not_resolved(
    host: Any, caplog: pytest.LogCaptureFixture
) -> None:
    host.items.rows[ITEM_ID]["metadata"]["a2a_push_targets"] = [
        {"url": GOOD, "token_ref": f"env://{NAME}"},
        {"url": BAD, "token_ref": f"env://{NAME}"},
    ]
    told: list[Any] = []
    stops = iter((False, True))
    service = PushDeliveryService(
        host.worker,
        lambda: host.who,
        sleep=lambda _s: asyncio.sleep(0),
        emit=lambda event, fields: told.append((event, dict(fields))),
    )
    asyncio.run(service.run(lambda: next(stops)))
    assert told == [("a2a_push_references_refused", {"targets": 2})]

    with caplog.at_level(logging.WARNING):
        assert len(_finish(host)) == 2
    ended = [r for r in host.items.rows.values() if r["kind"] == "a2a_push"]
    assert [(r["status"], r["error_ref"]) for r in ended] == [("failed", REFUSED)] * 2
    assert host.worker._post.posts == [] and REFUSED in caplog.text


def test_the_own_token_reaches_the_own_receiver_and_nothing_else_shows_it(
    host: Any, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        said = _set(_client(host), GOOD, token=OWN)
        assert _shown(said)["hasToken"] is True
        written = json.dumps(host.items.rows)
        _finish(host)
    [(url, headers, _body)] = host.worker._post.posts
    assert (url, headers["Authorization"]) == (GOOD, f"Bearer {OWN}")
    for shown in (said.text, written, json.dumps(host.items.rows), caplog.text):
        assert OWN not in shown


@pytest.mark.parametrize("change", ["url", "owner_ref", "token_handle"])
def test_a_token_goes_only_to_the_receiver_and_for_the_person_it_was_given_for(
    host: Any, change: str
) -> None:
    """Somebody who can write an item of the queue still gets no token of another."""
    _set(_client(host), GOOD, token=OWN)
    submit = host.items.submit

    def forged(request: dict[str, Any]) -> Any:
        other = {"url": BAD, "owner_ref": "somebody-else", "token_handle": "env://X"}
        request["metadata"][change] = other[change]
        return submit(request)

    host.items.submit = forged
    assert [outcome for _id, outcome in _finish(host)] == ["deferred"]
    assert host.worker._post.posts == []


@pytest.mark.parametrize("token", ["", "two words", "line\nbreak", "ü"])
def test_a_token_that_is_no_header_value_is_refused(host: Any, token: str) -> None:
    assert _set(_client(host), GOOD, token=token).status_code == 400
    assert _targets(host) == [] and host.place == Place()


def _signed(key: str, headers: dict[str, str], body: dict[str, Any]) -> bool:
    text = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    message = headers["X-Arbora-Timestamp"].encode() + b"." + text
    mac = hmac.new(key.encode(), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(headers["X-Arbora-Signature"], mac)


@pytest.mark.parametrize("extra", [{}, {"token": OWN}])
def test_arbora_signs_with_a_key_of_its_own_that_the_owner_sees_once(
    host: Any, extra: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    """The receiver can not guess a token from the signature, because none is in it."""
    client = _client(host)
    first = _shown(_set(client, GOOD, **extra))
    second = _shown(_set(client, GOOD, **extra))
    assert first["signatureKey"] != second["signatureKey"]
    assert len(host.place) == 1  # the key of the first registration is forgotten
    written = json.dumps(host.items.rows)
    with caplog.at_level(logging.DEBUG):
        _finish(host)
    [(_url, headers, body)] = host.worker._post.posts
    assert _signed(second["signatureKey"], headers, body)
    assert not any(_signed(key, headers, body) for key in (first["signatureKey"], OWN))
    assert ("Authorization" in headers) is bool(extra)
    assert host.place == {}  # nothing stays when nobody needs it
    for shown in (written, json.dumps(host.items.rows), caplog.text):
        assert second["signatureKey"] not in shown


def test_a_finished_task_tells_each_new_registration_with_its_own_key(
    host: Any,
) -> None:
    host.items.rows[ITEM_ID]["status"] = "succeeded"
    client = _client(host)
    keys = [_shown(_set(client, GOOD))["signatureKey"] for _ in range(2)]
    asyncio.run(host.worker.run_once((host.who,)))
    posts = host.worker._post.posts
    assert [_signed(k, *post[1:]) for k, post in zip(keys, posts, strict=True)] == [
        True,
        True,
    ]
    assert host.place == {}


def test_a_registration_that_does_not_count_leaves_no_secret(host: Any) -> None:
    host.items.cas_metadata = lambda **_kw: {"outcome": "conflict"}
    assert _set(_client(host), GOOD, token=OWN).status_code == 400
    assert host.place == {}


def test_a_restart_loses_neither_key_nor_token(host: Any) -> None:
    key = _shown(_set(_client(host), GOOD, token=OWN))["signatureKey"]
    host.worker.run_once = _nobody  # this process stops before it delivers
    _finish(host)
    post = Target(200)
    other = world(host.items, clock=host.clock, post=post, place=host.place)
    asyncio.run(other.worker.run_once((other.who,)))
    [(_url, headers, body)] = post.posts
    assert _signed(key, headers, body) and headers["Authorization"] == f"Bearer {OWN}"


async def _nobody(_sessions: Any) -> list[tuple[str, str]]:
    return []
