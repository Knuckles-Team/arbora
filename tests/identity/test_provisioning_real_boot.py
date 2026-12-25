"""Whom the directory or SCIM takes out loses the sessions at once (ARBORA-IDENTITY-R060)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from typing import Any

import pytest

from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from arbora.identity.disabling import ENDED_EVENT
from arbora.identity.scim import SCIM_PATCH_SCHEMA, SCIM_USER_SCHEMA
from tests.identity.test_provider_sign_in_real_boot import (
    CLIENT,
    _api,
    _is_out,
    call,
    enter,
)
from tests.identity.test_sessions_end_real_boot import _set_up
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, PROCESS_SUBJECT
from tests.test_real_boot_everyday_person import _as

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-IDENTITY-R060"),
]


def _ordered(env: dict[str, str], *order: str) -> Any:
    done = subprocess.run(
        [sys.executable, "-m", "tests.identity._provision_once", *order],
        env={**env, "PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-4000:]
    return json.loads(done.stdout.splitlines()[-1])


def _patch(*operations: dict[str, Any]) -> dict[str, Any]:
    return {"schemas": [SCIM_PATCH_SCHEMA], "Operations": list(operations)}


def _first_directory(who: str) -> list[Any]:
    """What a directory sends that writes whole users: look up, create, read, change."""
    user = {
        "schemas": [SCIM_USER_SCHEMA],
        "userName": f"{who}@people.example",
        "name": {"givenName": who.title(), "familyName": "Sample"},
        "emails": [{"primary": True, "value": f"{who}@people.example", "type": "work"}],
        "displayName": f"{who.title()} Sample",
        "locale": "en-US",
        "externalId": who,
        "groups": [],
        "active": True,
    }
    asked = {"filter": f'userName eq "{user["userName"]}"', "startIndex": 1, "count": 9}
    return [
        ["GET", "/Users", {"startIndex": 1, "count": 2}, None],
        ["GET", "/Groups", {"startIndex": 1, "count": 100}, None],
        ["GET", "/Users", asked, None],
        ["POST", "/Users", {}, user],
        ["GET", "/Users/{id}", {}, None],
        ["PUT", "/Users/{id}", {}, {**user, "displayName": "Another Name"}],
        ["GET", "/Users", {"startIndex": 1, "count": 100}, None],
    ]


def _second_directory(who: str) -> list[Any]:
    """What a directory sends that writes single fields, with ``active`` as text."""
    more = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
    user = {
        "schemas": [SCIM_USER_SCHEMA, more],
        "userName": f"{who}@staff.example",
        "externalId": who,
        "active": True,
        "meta": {"resourceType": "User"},
    }
    off = _patch({"op": "Replace", "path": "active", "value": "False"})
    return [
        ["GET", "/Users", {"filter": f'externalId eq "{who}"'}, None],
        ["GET", "/Users", {"filter": f'userName eq "{user["userName"]}"'}, None],
        ["POST", "/Users", {}, user],
        ["GET", "/Users/{id}", {}, None],
        ["PATCH", "/Users/{id}", {}, off],
        ["DELETE", "/Users/{id}", {}, None],
    ]


async def _ends_of_a_word(stack: dict[str, Any]) -> list[str]:
    """The lines of the audit about an administrator who ended a directory's word."""

    async def read(client: Any) -> Any:
        return await client.admin.audit_list(chain="graph", op=ENDED_EVENT)

    page = await _as(stack, PROCESS_SUBJECT, ("audit:operator",), read)
    return [str(record["event_line"]) for record in page["records"]]


def _is_in(stack: dict[str, Any], person: Any, token: str) -> None:
    assert call(person, "agents.tasks.list", {})[0] == 200
    assert _api(stack, token).status_code == 200


def _is_gone(stack: dict[str, Any], person: Any, token: str) -> None:
    """The session and the old token have ended, and nobody else took their place."""
    assert person.session().get("authenticated") is not True
    assert call(person, "agents.tasks.list", {})[0] == 401
    _is_out(stack, token, 401, "TOKEN_SUPERSEDED")


def _calls(env: dict[str, str], provider: str, *calls: Any) -> tuple[list[int], Any]:
    """The statuses and the bodies of these calls of one directory."""
    answers = _ordered(env, "scim", provider, json.dumps(calls))
    return [status for status, _ in answers], [body for _, body in answers]


def _the_sync_disables(stack: Any, env: Any, provider: Any, ada: Any, bob: Any) -> None:
    assert _ordered(env, "disable", "ada") == 1
    _is_gone(stack, *ada)
    _is_in(stack, *bob)
    time.sleep(1.1)  # a token states whole seconds
    new = {"azp": CLIENT, "iat": int(time.time())}
    _is_out(stack, provider._token("ada", new), 403, "PERSON_REFUSED")


def _named_before_the_sign_in(stack: Any, env: Any, sign_in: Any) -> None:
    """A directory names a person before the first sign-in: one account."""
    status, bodies = _calls(env, "own", *_first_directory("cleo"))
    assert status == [200, 200, 200, 201, 200, 200, 200]
    assert [body["totalResults"] for body in (*bodies[:3], bodies[-1])] == [0, 0, 0, 1]
    account = bodies[3]["id"]
    cleo = sign_in("cleo")
    # The other directory does not learn of her, and can not take her out.
    off = _patch({"op": "replace", "value": {"active": False}})
    disable = ["PATCH", f"/Users/{account}", {}, off]
    asked = ["GET", "/Users", {"filter": 'externalId eq "cleo"'}, None]
    every: list[Any] = ["GET", "/Users", {}, None]
    same = ["POST", "/Users", {}, _first_directory("cleo")[3][3]]
    status, bodies = _calls(env, "two", asked, every, disable, same)
    assert status == [200, 200, 404, 403]
    assert bodies[0]["Resources"] == bodies[1]["Resources"] == []
    _is_in(stack, *cleo)
    status, bodies = _calls(env, "own", disable)
    assert (status, bodies[0]["active"]) == ([200], False)
    _is_gone(stack, *cleo)
    _an_administrator_ends_the_word(stack, env, account)
    sign_in("cleo")


def _an_administrator_ends_the_word(stack: Any, env: Any, account: str) -> None:
    """The directory of a person is gone; the audit names who let them in again."""
    assert asyncio.run(_ends_of_a_word(stack)) == []
    assert _ordered(env, "enable", account) == {"status": "active"}
    lines = asyncio.run(_ends_of_a_word(stack))
    assert len(lines) == 2 and all(account in line for line in lines), lines
    # Her tokens ended with the disabling, with room for clocks that differ.
    time.sleep(32)


def _named_after_the_sign_in(stack: Any, env: Any, bob: Any) -> None:
    """A directory names a person who signed in before: also one account."""
    status, bodies = _calls(env, "own", *_second_directory("bob"))
    assert status == [200, 200, 201, 200, 200, 204]
    assert bodies[4]["active"] is False
    _is_gone(stack, *bob)


def _arbora_disabled_stays_out(stack: Any, env: Any, provider: Any, dora: Any) -> None:
    """A directory can not bring back whom somebody else disabled."""
    status, bodies = _calls(env, "own", _first_directory("dora")[3])
    assert status == [201]
    _is_in(stack, *dora)
    assert _ordered(env, "disable", "dora") == 1
    _is_gone(stack, *dora)
    on = _patch({"op": "replace", "path": "active", "value": True})
    enable: list[Any] = ["PATCH", f"/Users/{bodies[0]['id']}", {}, on]
    status, bodies = _calls(env, "own", enable)
    assert (status, bodies[0]["active"]) == ([200], False)
    time.sleep(1.1)  # a token states whole seconds
    new = {"azp": CLIENT, "iat": int(time.time())}
    _is_out(stack, provider._token("dora", new), 403, "PERSON_REFUSED")


def test_who_is_taken_out_at_the_provider_loses_the_sessions() -> None:
    assert "identity:admin" not in PROCESS_IDENTITY_ROLES
    with _set_up() as (stack, env, provider, browser):

        def signed_in(name: str) -> tuple[Any, str]:
            person = enter(provider, browser, name)
            token = provider._token(name, {"azp": CLIENT, "iat": int(time.time())})
            _is_in(stack, person, token)
            return person, token

        ada, bob = signed_in("ada"), signed_in("bob")
        _the_sync_disables(stack, env, provider, ada, bob)
        _named_before_the_sign_in(stack, env, signed_in)
        _named_after_the_sign_in(stack, env, bob)
        _arbora_disabled_stays_out(stack, env, provider, signed_in("dora"))
