"""Arbora answers the web interface who a person is (ARBORA-IDENTITY-R009.3)."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from typing import Any

import pytest

from arbora.security import auth, bearer, people, request_identity
from arbora.security.actor_context import ActorContext, SessionUse
from arbora.webui_host.own_address import announce_own_address, own_api_url
from arbora.webui_host.person_answers import person_answers, person_factory_kwargs

overstory = pytest.importorskip("overstory.people")

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R009.3")

KEYS: Any = object()
PERSON = ActorContext(
    actor_id="usr:1",
    person_id="usr:1",
    person_label="ada",
    roles=("person", "kg:read"),
    tenant_id="acme",
    authenticated=True,
    used_by=SessionUse.REQUEST,
)
TOKEN_FACTS = bearer.VerifiedBearer(
    subject="provider-subject",
    tenant="acme",
    client="web",
    scopes=("kg:admin",),
    expires_at=1,
    page_roles=("webui:reader",),
)


def _doors(monkeypatch: pytest.MonkeyPatch, answer: ActorContext | Exception) -> None:
    async def precheck(_token: str, *, key_cache: Any) -> bearer.VerifiedBearer:
        assert key_cache is KEYS
        return TOKEN_FACTS

    async def actor(_token: str, *, keys: Any) -> ActorContext:
        assert keys is KEYS
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(bearer, "precheck_bearer", precheck)
    monkeypatch.setattr(request_identity, "actor_from_bearer_token", actor)


def _ask() -> Any:
    async def ask() -> Any:
        return await person_answers(KEYS)("token")

    return asyncio.run(ask())


# spec: ARBORA-IDENTITY-R009.3
def test_the_rights_are_the_directorys_and_not_the_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _doors(monkeypatch, PERSON)
    person = _ask()
    assert (person.actor_id, person.subject) == ("usr:1", "provider-subject")
    assert (person.label, person.tenant_id, person.human) == ("ada", "acme", True)
    assert person.roles == ("person", "kg:read", "webui:reader")


# spec: ARBORA-IDENTITY-R009.3
@pytest.mark.parametrize(
    ("fault", "status"),
    [
        (PermissionError("internal detail"), 401),
        (auth.TokenValidationError(status_code=401, detail="internal detail"), 401),
        (bearer.BearerRefused(bearer.BearerRefusal.EXPIRED), 401),
    ],
)
def test_a_refusal_has_a_sentence_and_no_internal_text(
    monkeypatch: pytest.MonkeyPatch, fault: Exception, status: int
) -> None:
    _doors(monkeypatch, fault)
    with pytest.raises(overstory.PersonRefused) as refused:
        _ask()
    assert refused.value.status == status
    assert refused.value.sentence == "Sign in again."


# spec: ARBORA-IDENTITY-R009.3
def test_somebody_who_is_not_admitted_reads_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    said = people.PersonRefused("PERSON_REFUSED")
    _doors(monkeypatch, said)
    with pytest.raises(overstory.PersonRefused) as refused:
        _ask()
    assert refused.value.sentence == people.SENTENCES["PERSON_REFUSED"]
    assert refused.value.status == said.status_code


# spec: ARBORA-IDENTITY-R009.3
def test_an_unauthenticated_answer_admits_nobody(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _doors(monkeypatch, ActorContext(actor_id="x", used_by=SessionUse.REQUEST))
    with pytest.raises(overstory.PersonRefused):
        _ask()


# spec: ARBORA-IDENTITY-R009.3
def test_the_web_interface_must_be_able_to_ask() -> None:
    def new(*, person_of: Any = None, host_sessions: Any = None) -> None: ...

    def old(*, person_of: Any = None) -> None: ...

    factory: Callable[..., None] = new
    assert set(person_factory_kwargs(factory, "oidc", KEYS, port=1)) == {
        "person_of",
        "host_sessions",
    }
    assert person_factory_kwargs(old, "none", KEYS, port=1) == {}
    with pytest.raises(RuntimeError, match=r"Update overstory to 3\.2\.0"):
        person_factory_kwargs(old, "oidc", KEYS, port=1)


# spec: ARBORA-IDENTITY-R009.3
@pytest.mark.parametrize(
    ("host", "address"),
    [
        ("0.0.0.0", "http://127.0.0.1:9100/api/v1"),
        ("::", "http://127.0.0.1:9100/api/v1"),
        ("", "http://127.0.0.1:9100/api/v1"),
        ("::1", "http://[::1]:9100/api/v1"),
        ("10.0.0.4", "http://10.0.0.4:9100/api/v1"),
        ("arbora", "http://arbora:9100/api/v1"),
    ],
)
def test_the_page_sends_a_chat_message_to_the_port_arbora_serves(host, address):
    assert own_api_url(host, 9100) == address


# spec: ARBORA-IDENTITY-R009.3
def test_a_configured_address_stays(monkeypatch):
    monkeypatch.setenv("ARBORA_API_URL", "https://arbora.example/api/v1")
    announce_own_address("127.0.0.1", 9100)
    assert os.environ["ARBORA_API_URL"] == "https://arbora.example/api/v1"


# spec: ARBORA-IDENTITY-R009.3
def test_the_announced_address_is_the_served_one(monkeypatch):
    monkeypatch.setenv("ARBORA_API_URL", "")
    monkeypatch.delenv("ARBORA_API_URL")
    announce_own_address("0.0.0.0", 9100, tls=True)
    assert os.environ["ARBORA_API_URL"] == "https://127.0.0.1:9100/api/v1"
