"""A person's present rights from recorded engine answers (ARBORA-IDENTITY-R009.3)."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.identity import people_directory
from arbora.identity.engine import IdentityUnavailable
from arbora.identity.people_directory import EngineDirectory
from arbora.identity.present_person import present_person

#: Nothing here asks from when on a person's tokens count.
UNUSED: Any = object()

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R009.3")

ADA = "usr:00000000-0000-4000-8000-000000000001"
# The shapes are those of a running engine; the id is made up.
USER = {
    "created_at_ms": 1797970446858,
    "has_password": False,
    "is_bootstrap": False,
    "kind": "human",
    "last_login_at_ms": 1797970446858,
    "principal_id": ADA,
    "recovery_codes_left": 0,
    "roles": ["user"],
    "source": "jit:primary-oidc",
    "status": "active",
    "totp_enrolled": False,
    "username": "ada",
}
REACHED = {
    "agent_id": ADA,
    "role": "Agent",
    "roles": ["idm:person", "idm:tenant:boot", "idm:user", "idm:policy:x", "kg:admin"],
    "teams": [],
}
ROLES = [
    {"role_id": "person", "scopes": ["kg:read", "work:write"], "graph_grants": []},
    {"role_id": "tenant:boot", "scopes": [], "graph_grants": []},
    {"role_id": "user", "scopes": ["identity:self"], "graph_grants": []},
    {"role_id": "administrator", "scopes": ["kg:admin"], "graph_grants": []},
]
GROUPS: list[dict[str, Any]] = [
    {"group_id": "action-approvers", "members": {}, "mfa_required": False, "roles": []},
    {"group_id": "guarded", "members": {}, "mfa_required": True, "roles": []},
]


def test_the_roles_of_the_providers_rules_count_and_no_other_name() -> None:
    person = present_person(ADA, USER, REACHED, ROLES, GROUPS)
    # The record itself names only ``user``; the rules gave the other two.
    assert person.roles == ("person", "tenant:boot", "user")
    assert person.scopes == ("identity:self", "kg:read", "work:write")
    assert (person.status, person.kind, person.username) == ("active", "human", "ada")
    assert not person.is_bootstrap and not person.mfa_required and not person.groups


def test_a_group_with_a_second_factor_is_seen() -> None:
    groups = [GROUPS[0], {**GROUPS[1], "members": {ADA: "local"}}]
    person = present_person(ADA, USER, REACHED, ROLES, groups)
    assert person.mfa_required and person.groups == ("guarded",)


def test_a_disabled_person_holds_nothing() -> None:
    disabled = {**USER, "status": "disabled"}
    for reached in (None, REACHED):
        person = present_person(ADA, disabled, reached, ROLES, GROUPS)
        assert (person.status, person.roles, person.scopes) == ("disabled", (), ())


@pytest.mark.parametrize(
    ("part", "answer"),
    [
        (0, None),
        (0, {**USER, "principal_id": "usr:other"}),
        (1, None),
        (1, {**REACHED, "agent_id": "usr:other"}),
        (1, {**REACHED, "roles": "idm:administrator"}),
        (2, None),
        (2, ["administrator"]),
        (3, None),
    ],
)
def test_an_incomplete_answer_refuses(part: int, answer: Any) -> None:
    parts: list[Any] = [USER, REACHED, ROLES, GROUPS]
    parts[part] = answer
    with pytest.raises(IdentityUnavailable):
        present_person(ADA, *parts)


def test_the_process_asks_and_never_resolves_a_person_by_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from medulla.generated import security

    from arbora.security import anonymous

    values = {"get": USER, "list_roles": ROLES, "list_groups": GROUPS}
    asked: list[str] = []

    async def send(_client: Any, params: Any, _graph: str) -> Any:
        # The engine refuses ``user.resolve`` to everybody.
        asked.append(params["op"]["op"])
        return SimpleNamespace(payload={"value": values[params["op"]["op"]]})

    async def get_identity(principal: str) -> Any:
        return REACHED if principal == ADA else None

    async def connect() -> Any:
        return SimpleNamespace(consensus=SimpleNamespace(get_identity=get_identity))

    async def broker() -> Any:
        raise AssertionError("the broker reads nobody's rights")

    monkeypatch.setattr(security, "send_identity", send)
    monkeypatch.setattr(security, "decode_identity", lambda answer: answer)
    monkeypatch.setattr(anonymous, "client_scope", lambda *_: nullcontext())
    directory = EngineDirectory(
        connect, "graph", broker=broker, process=dict, cutoffs=UNUSED
    )
    person = asyncio.run(directory.current(ADA))
    assert person.scopes == ("identity:self", "kg:read", "work:write")
    assert sorted(asked) == ["get", "list_groups", "list_roles"]


def test_a_change_of_roles_is_reserved_and_closed_with_one_bounded_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.security import anonymous

    entries: list[dict[str, Any]] = []

    async def audit_append(**entry: Any) -> None:
        # An entry goes to the disk, so it can take longer than a read may.
        await asyncio.sleep(0.03)
        # The chain refuses an outcome without a reservation of the same content.
        if entry["status"] != "reserved":
            assert {**entries[-1], "status": "ok"} == entry
        assert all(len(value) <= 256 for value in entry["evidence"].values())
        entries.append(entry)

    async def connect() -> Any:
        return SimpleNamespace(admin=SimpleNamespace(audit_append=audit_append))

    async def broker() -> Any:
        raise AssertionError("the process records")

    monkeypatch.setattr(anonymous, "client_scope", lambda *_: nullcontext())
    directory = EngineDirectory(
        connect, "graph", broker=broker, process=dict, cutoffs=UNUSED
    )
    monkeypatch.setattr(people_directory, "READ_S", 0.01)
    many = ",".join(f"role-{n}" for n in range(60))
    asyncio.run(directory.record(ADA, "person", many, "a note"))
    assert [entry["status"] for entry in entries] == ["reserved", "ok"]
    evidence = entries[0]["evidence"]
    assert (evidence["principal"], evidence["before"]) == (ADA, "person")
    assert evidence["note"] == "a note" and "sha256:" in evidence["after"]
