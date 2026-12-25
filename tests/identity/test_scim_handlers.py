"""What the SCIM handlers ask of the port of one provider (R011.2.3, R011.3)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.identity.scim import (
    SCIM_PATCH_SCHEMA,
    SCIM_USER_SCHEMA,
    ScimPage,
    ScimPerson,
    ScimUser,
    ScimUserInvalid,
    scim_create_user,
    scim_deactivate_user,
    scim_patch_user,
    scim_update_user,
    sought,
)

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R011.2.3")
_PAYLOAD = {"schemas": [SCIM_USER_SCHEMA], "userName": "ada", "active": True}
_ADA = ScimPerson("one", "u1", "ada", "subject-1", active=False)


class _Port:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    async def create_user(self, user: ScimUser) -> ScimPerson:
        self.calls.append(("create", user))
        return _ADA

    async def get_user(self, user_id: str) -> ScimPerson:
        return _ADA

    async def find_user(self, field: str, value: str) -> ScimPerson | None:
        return _ADA

    async def list_users(self, start: int, count: int) -> ScimPage:
        return ScimPage((_ADA,), 1)

    async def update_user(self, user_id: str, user: ScimUser) -> ScimPerson:
        self.calls.append(("update", user_id, user.active))
        return _ADA

    async def set_active(self, user_id: str, active: bool) -> ScimPerson:
        self.calls.append(("active", user_id, active))
        return _ADA

    async def deactivate_user(self, user_id: str) -> None:
        self.calls.append(("deactivate", user_id))


def _patch(*operations: Any) -> dict[str, Any]:
    return {"schemas": [SCIM_PATCH_SCHEMA], "Operations": list(operations)}


async def test_create_calls_port_with_validated_user() -> None:
    port = _Port()
    assert await scim_create_user(port, _PAYLOAD) == _ADA
    assert port.calls == [("create", ScimUser(user_name="ada", active=True))]


async def test_deactivate_calls_port() -> None:
    port = _Port()
    await scim_deactivate_user(port, "u1")
    assert port.calls == [("deactivate", "u1")]


async def test_a_change_without_active_brings_nobody_back() -> None:
    port = _Port()
    without = {key: value for key, value in _PAYLOAD.items() if key != "active"}
    await scim_update_user(port, "u1", without)
    await scim_update_user(port, "u1", _PAYLOAD)
    assert port.calls == [("update", "u1", None), ("update", "u1", True)]


@pytest.mark.parametrize(
    "payload", [{"userName": "ada"}, {"schemas": [SCIM_USER_SCHEMA]}]
)
async def test_invalid_payload_refused_before_port(payload: dict[str, Any]) -> None:
    port = _Port()
    with pytest.raises(ScimUserInvalid):
        await scim_create_user(port, payload)
    assert port.calls == []


@pytest.mark.spec("ARBORA-IDENTITY-R011.3")
@pytest.mark.parametrize(
    "operation",
    [
        {"op": "replace", "value": {"active": False}},
        {"op": "Replace", "path": "active", "value": "False"},
        {"op": "replace", "path": f"{SCIM_USER_SCHEMA}:active", "value": False},
        {"op": "add", "path": "Active", "value": "false"},
        {"op": "Replace", "path": "active", "value": [{"value": "False"}]},
        {"op": "replace", "value": {"active": False, "Active": True}},
    ],
)
async def test_a_patch_disables_in_each_form_that_directories_send(
    operation: dict[str, Any],
) -> None:
    port = _Port()
    await scim_patch_user(port, "u1", _patch(operation))
    assert port.calls == [("active", "u1", False)]


@pytest.mark.spec("ARBORA-IDENTITY-R011.3")
@pytest.mark.parametrize(
    "said",
    [
        {"Active": False},
        {"active": "False"},
        {"active": False, "Active": True},
        {"Active": True, "active": "false"},
    ],
)
@pytest.mark.parametrize("name", ["ada", None])
async def test_a_put_disables_in_each_form_and_before_it_is_refused(
    said: dict[str, Any], name: str | None
) -> None:
    port = _Port()
    without = {key: value for key, value in _PAYLOAD.items() if key != "active"}
    asked = scim_update_user(port, "u1", {**without, "userName": name, **said})
    if name is None:
        with pytest.raises(ScimUserInvalid):
            await asked
    else:
        await asked
    assert port.calls[0] == ("active", "u1", False)


@pytest.mark.spec("ARBORA-IDENTITY-R011.3")
@pytest.mark.parametrize("beside", [7, {"op": "replace", "value": "x"}])
@pytest.mark.parametrize("first", [True, False])
async def test_a_patch_disables_beside_an_operation_that_nobody_can_read(
    beside: Any, first: bool
) -> None:
    port, off = _Port(), {"op": "replace", "path": "active", "value": False}
    with pytest.raises(ScimUserInvalid, match="the person is disabled"):
        both = [off, beside] if first else [beside, off]
        await scim_patch_user(port, "u1", _patch(*both))
    assert port.calls == [("active", "u1", False)]


@pytest.mark.spec("ARBORA-IDENTITY-R011.3")
@pytest.mark.parametrize(
    ("operations", "kind", "done"),
    [
        # Whoever is to go out goes out, also when the rest is refused.
        ([("active", False), ("displayName", "Ada")], "invalidPath", [False]),
        ([("active", True), ("displayName", "Ada")], "invalidPath", []),
        ([("displayName", "Ada")], "invalidPath", []),
        ([("active", "perhaps")], "invalidValue", []),
        ([("active", 0)], "invalidValue", []),
        ([], "invalidSyntax", []),
    ],
)
async def test_a_patch_never_says_done_for_what_was_not_done(
    operations: list[tuple[str, Any]], kind: str, done: list[bool]
) -> None:
    port = _Port()
    asked = [{"op": "replace", "path": path, "value": to} for path, to in operations]
    with pytest.raises(ScimUserInvalid) as refused:
        await scim_patch_user(port, "u1", _patch(*asked))
    assert refused.value.kind == kind
    assert port.calls == [("active", "u1", active) for active in done]


@pytest.mark.spec("ARBORA-IDENTITY-R011.3")
def test_one_equality_is_the_only_filter() -> None:
    assert sought('userName eq "ada@one.example"') == ("userName", "ada@one.example")
    assert sought('externalid EQ "a \\"b\\""') == ("externalId", 'a "b"')
    for other in (
        "",
        'userName sw "a"',
        'userName eq "a" or userName eq "b"',
        'displayName eq "a"',
        "userName eq a",
        'userName eq "\\x"',
        'userName eq ""',
    ):
        with pytest.raises(ScimUserInvalid) as refused:
            sought(other)
        assert refused.value.kind == "invalidFilter"
