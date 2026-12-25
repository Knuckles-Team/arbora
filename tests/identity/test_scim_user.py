"""Bound tests for the typed SCIM User resource model (R011.2.1)."""

import pytest

from arbora.identity.engine import IdentityUnavailable
from arbora.identity.scim import SCIM_USER_SCHEMA, ScimUser

_ID = "ARBORA-IDENTITY-R011.2.1"


def _payload(**extra: object) -> dict[str, object]:
    return {"schemas": [SCIM_USER_SCHEMA], "userName": "alice", **extra}


@pytest.mark.spec("ARBORA-IDENTITY-R011.2.1")
def test_scim_user_parses_valid_payload() -> None:
    user = ScimUser.from_payload(_payload(externalId="x1", active=False))
    assert (user.user_name, user.active, user.external_id) == ("alice", False, "x1")


@pytest.mark.spec("ARBORA-IDENTITY-R011.2.1")
def test_scim_user_keeps_an_unsaid_state_apart() -> None:
    assert ScimUser.from_payload(_payload()).active is None


@pytest.mark.spec("ARBORA-IDENTITY-R011.2.1")
def test_scim_user_refuses_missing_schema() -> None:
    with pytest.raises(IdentityUnavailable):
        ScimUser.from_payload({"userName": "alice"})


@pytest.mark.spec("ARBORA-IDENTITY-R011.2.1")
def test_scim_user_refuses_blank_user_name() -> None:
    with pytest.raises(IdentityUnavailable):
        ScimUser(user_name="  ")
    with pytest.raises(IdentityUnavailable):
        ScimUser.from_payload({"schemas": [SCIM_USER_SCHEMA]})


@pytest.mark.spec("ARBORA-IDENTITY-R011.2.1")
def test_scim_user_refuses_an_unreadable_active() -> None:
    with pytest.raises(IdentityUnavailable):
        ScimUser.from_payload(_payload(active="perhaps"))


@pytest.mark.spec("ARBORA-IDENTITY-R011.2.1")
def test_scim_user_refuses_empty_external_id() -> None:
    with pytest.raises(IdentityUnavailable):
        ScimUser(user_name="alice", external_id="")
