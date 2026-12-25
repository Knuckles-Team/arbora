"""Whom the directory or SCIM takes out loses the sessions at once (ARBORA-IDENTITY-R060)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import Any

import pytest

from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from tests.identity.test_provider_sign_in_real_boot import (
    CLIENT,
    _api,
    _is_out,
    call,
    enter,
)
from tests.identity.test_sessions_end_real_boot import _set_up
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S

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


def _is_in(stack: dict[str, Any], person: Any, token: str) -> None:
    assert call(person, "agents.tasks.list", {})[0] == 200
    assert _api(stack, token).status_code == 200


def _is_gone(stack: dict[str, Any], person: Any, token: str) -> None:
    """The session and the old token have ended, and nobody else took their place."""
    assert person.session().get("authenticated") is not True
    assert call(person, "agents.tasks.list", {})[0] == 401
    _is_out(stack, token, 401, "TOKEN_SUPERSEDED")


def test_who_is_taken_out_at_the_provider_loses_the_sessions() -> None:
    assert "identity:admin" not in PROCESS_IDENTITY_ROLES
    with _set_up() as (stack, env, provider, browser):

        def signed_in(name: str) -> tuple[Any, str]:
            person = enter(provider, browser, name)
            token = provider._token(name, {"azp": CLIENT, "iat": int(time.time())})
            _is_in(stack, person, token)
            return person, token

        ada, bob = signed_in("ada"), signed_in("bob")
        assert _ordered(env, "disable", "ada") == 1
        _is_gone(stack, *ada)
        _is_in(stack, *bob)
        time.sleep(1.1)  # a token states whole seconds
        new = {"azp": CLIENT, "iat": int(time.time())}
        _is_out(stack, provider._token("ada", new), 403, "PERSON_REFUSED")

        # SCIM names a person before the first sign-in: both lead to one account.
        cleo = _ordered(env, "create", "cleo", "cleo")
        account = signed_in("cleo")
        assert _ordered(env, "create", "cleo", "cleo") == cleo
        _ordered(env, "remove", cleo)
        _is_gone(stack, *account)
        # And after it: SCIM finds the account that the sign-in made.
        _ordered(env, "remove", _ordered(env, "create", "bob", "bob"))
        _is_gone(stack, *bob)
