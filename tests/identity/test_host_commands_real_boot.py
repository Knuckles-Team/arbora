"""``arbora-identity`` on a fresh installation (ARBORA-IDENTITY-R013.5).

The commands run as an operator runs them: the console command in its own process, with a
terminal, beside a served arbora whose service identity holds exactly the generated roles.
"""

from __future__ import annotations

import asyncio
import json
import os
import pty
import secrets
import select
import subprocess
import sys
import time
from typing import Any

import httpx
import pytest

from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from tests.test_real_boot import (
    AUDIENCE,
    BROKER_SUBJECT,
    HEAVY_BOOT_TEST_TIMEOUT_S,
    ISSUER,
    POLICY_VERSION,
    PROCESS_SUBJECT,
    TENANT,
    TENANT_GRAPH,
    _booted_stack,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-IDENTITY-R013.5"),
]

PASSWORD = "correct-horse-battery-staple-1"  # sanitizer:ignore - synthetic
_MAIN = "import sys; from arbora.identity_cli import main; sys.exit(main())"


def run_command(env: dict[str, str], *argv: str, typed: str = "") -> tuple[int, Any]:
    """Run one ``arbora-identity`` command on a terminal and type ``typed`` when it asks."""
    controller, terminal = pty.openpty()
    process = subprocess.Popen(
        [sys.executable, "-c", _MAIN, *argv],
        env={**env, "PYTHONPATH": os.pathsep.join(sys.path)},
        stdin=terminal,
        stdout=subprocess.PIPE,
        stderr=terminal,
        start_new_session=True,
    )
    os.close(terminal)
    shown, sent, ends = b"", not typed, time.monotonic() + 240
    try:
        while process.poll() is None:
            assert time.monotonic() < ends, shown.decode(errors="replace")[-3000:]
            if not select.select([controller], [], [], 0.2)[0]:
                continue
            try:
                shown += os.read(controller, 4096)
            except OSError:  # the command closed its terminal
                break
            if not sent and (b"password: " in shown or b"to go on: " in shown):
                os.write(controller, typed.encode() + b"\n")
                sent = True
        out, _ = process.communicate(timeout=60)
    finally:
        os.close(controller)
        process.kill()
    lines = [line for line in out.decode().splitlines() if line.startswith("{")]
    assert lines, shown.decode(errors="replace")[-3000:]
    print(argv, process.returncode, shown.decode(errors="replace")[-3000:])
    return process.returncode, json.loads(lines[-1])


async def _engine(stack: dict[str, Any], who: str, scopes: list[str], *op: Any) -> Any:
    """One engine ``Identity`` operation as ``who`` with ``scopes``."""
    from medulla import MedullaClient

    from arbora.identity.engine_admin import EngineIdentityAdmin

    claims = {
        "principal": who,
        "tenant": TENANT,
        "audience": AUDIENCE,
        "agent_id": who,
        "roles": [],
        "scopes": scopes,
        "policy_version": POLICY_VERSION,
        "delegation": [],
    }
    client = await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name=TENANT_GRAPH,
        verified_context=claims,
    )
    family, name, request, expect = op
    try:
        admin = EngineIdentityAdmin(graph=TENANT_GRAPH, timeout_s=60)
        return await admin.identity(
            client, claims, family, name, request, expect=expect
        )
    finally:
        await client.close()


def _sign_in(stack: dict[str, Any], password: str) -> str:
    """What ``/auth/login`` asks the engine, as the identity broker."""
    request = {
        "username": "root",
        "password": password,
        "session_token": secrets.token_urlsafe(32),
        "ip_prefix": "127.0.0.0/24",
    }
    answer = asyncio.run(
        _engine(
            stack,
            BROKER_SUBJECT,
            ["identity:authenticate"],
            "credential",
            "authenticate",
            request,
            "authenticate",
        )
    )
    return str(answer["outcome"])


def _served(stack: dict[str, Any], op_id: str, params: dict[str, Any]) -> Any:
    """One served operation, called with the token of arbora's own service identity."""
    return httpx.post(
        f"{stack['base_url']}/api/v1/ops/{op_id}",
        json=params,
        headers={"Authorization": f"Bearer {stack['service_token']}"},
        timeout=60,
    )


def _approvers(stack: dict[str, Any]) -> set[str]:
    """The members of the approver group in the engine's directory."""
    groups = asyncio.run(
        _engine(
            stack,
            PROCESS_SUBJECT,
            ["identity:read"],
            "access",
            "list_groups",
            None,
            "groups",
        )
    )
    return set(
        next(g for g in groups if g["group_id"] == "action-approvers")["members"]
    )


def test_first_administrator_and_first_approver_of_a_fresh_installation() -> None:
    seen: dict[str, Any] = {}
    with _booted_stack(
        process_token_roles=PROCESS_IDENTITY_ROLES,
        process_token_email=False,
        claim_tenant=False,
        before_serve=seen.update,
    ) as stack:
        env = seen["env"]
        claim = ("claim", "--username", "root")
        code, out = run_command(env, *claim, typed=PASSWORD)
        assert (code, out["ok"]) == (0, True), (out, stack["logs"]())

        # The account is in the store, not in a process.
        stack["restart_engine"]()
        stack["restart_arbora"]()
        assert _sign_in(stack, PASSWORD) == "ok"
        assert _sign_in(stack, "another-password-entirely") != "ok"
        code, out = run_command(env, *claim, typed="a-second-password-entirely")
        assert (code, out["detail"]["code"]) == (2, "CLAIM_ALREADY_DONE")
        assert _sign_in(stack, PASSWORD) == "ok"

        # The other host commands run with the same generated roles.
        for argv in (
            ("rotate",),
            ("register-idp", "--issuer", ISSUER),
            ("link-claim", "--provider", "primary-oidc", "--subject", "person-one"),
        ):
            code, out = run_command(env, *argv)
            assert (code, out["ok"]) == (0, True), out

        approver = ("add-approver", "--provider", "primary-oidc", "--subject")
        code, out = run_command(env, *approver, "person-one", typed="person-two")
        assert (code, out["detail"]["code"]) == (2, "NOT_CONFIRMED")
        code, out = run_command(env, *approver, "person-one", typed="person-one")
        assert (code, out["detail"].get("person")) == (0, "usr:bootstrap"), out
        assert _approvers(stack) == {"usr:bootstrap"}

        # One more approver beside a present one: only with the option, recorded first.
        second = {"username": "second", "kind": "human", "principal_id": "usr:second"}
        admin = ("identity:admin",)
        asyncio.run(
            _engine(
                stack,
                PROCESS_SUBJECT,
                list(admin),
                "user",
                "create",
                second,
                "principal",
            )
        )
        another = (*approver, "person-two", "--person", "usr:second")
        code, out = run_command(env, *another, typed="usr:second")
        assert (code, out["detail"]["code"]) == (2, "APPROVER_EXISTS")
        another = (*another, "--even-if-one-exists")
        code, out = run_command(env, *another, typed="usr:second")
        assert (code, out["detail"].get("person")) == (0, "usr:second"), out
        assert _approvers(stack) == {"usr:bootstrap", "usr:second"}

        code, out = run_command(env, "transition", "--to", "external")
        assert (code, out["ok"]) == (0, True), out

        # The running process can do none of this: neither a served operation under
        # its token nor the engine under its generated roles.
        member = {"group_id": "action-approvers", "principal_id": "usr:x"}
        served = _served(
            stack,
            "identity.groups.set_members",
            {"group_id": "action-approvers", "add": ["usr:x"], "remove": []},
        )
        assert served.status_code in {401, 403}, served.text
        for op in (
            ("config", "initialize", {"mode": "local"}, "principal"),
            ("access", "change_membership", {**member, "change": "add"}, "done"),
        ):
            with pytest.raises(Exception) as refused:
                asyncio.run(
                    _engine(stack, PROCESS_SUBJECT, list(PROCESS_IDENTITY_ROLES), *op)
                )
            assert getattr(refused.value, "code", "") in {
                "IDENTITY_NOT_AUTHORIZED",
                "ACCESS_DENIED",
            }


def test_the_generated_roles_hold_no_identity_administration() -> None:
    assert not {"identity:admin", "identity:authenticate"} & set(PROCESS_IDENTITY_ROLES)
