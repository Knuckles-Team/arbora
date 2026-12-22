"""The web page's host learns the local person from arbora."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from types import ModuleType

import pytest

from arbora.security import anonymous
from arbora.security.local_access import LocalAccess
from arbora.webui_host.local_entry import LocalEntry

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R004.1")


@dataclass
class _Person:
    actor_id: str
    subject: str
    tenant_id: str
    roles: tuple[str, ...]
    human: bool


class _Refused(Exception):
    pass


@pytest.fixture
def secret(monkeypatch, tmp_path):
    people = ModuleType("overstory.people")
    people.Person, people.PersonRefused = _Person, _Refused
    monkeypatch.setitem(sys.modules, "overstory", ModuleType("overstory"))
    monkeypatch.setitem(sys.modules, "overstory.people", people)
    holder = LocalAccess(8080, tmp_path / "access")
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "none")
    monkeypatch.setattr(anonymous, "_ACCESS", holder)
    monkeypatch.setattr(anonymous, "_WIDE_HOSTS", frozenset())
    return holder.secret_path.read_text()


def _scope(*extra):
    return {
        "type": "http",
        "method": "GET",
        "path": "/api/x",
        "client": ("127.0.0.1", 1),
        "headers": [(b"host", b"127.0.0.1:8080"), *extra],
    }


async def test_only_a_request_with_proof_is_the_person(secret):
    with pytest.raises(_Refused) as refused:
        await LocalEntry(8080).person(_scope())
    assert refused.value.args[:2] == (401, "LOCAL_SECRET_REQUIRED")
    assert "arbora open --port 8080" in refused.value.args[2]

    proof = (b"authorization", f"Bearer {secret}".encode())
    person = await LocalEntry(8080).person(_scope(proof))

    assert (person.actor_id, person.human) == ("anonymous", True)
    assert "kg:admin" in person.roles
