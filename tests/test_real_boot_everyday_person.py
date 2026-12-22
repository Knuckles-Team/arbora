"""A person without any audit right changes things, and the entry names them.

ARBORA-OPS-R036.1 over the real engine: the process writes each entry, the person can not.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from tests import test_real_boot as boot

pytestmark = boot.pytestmark

#: What an ordinary person holds; nothing here writes an audit entry.
EVERYDAY = (
    "arbora:caller",
    "kg:read",
    "kg:write",
    "kv:read",
    "kv:write",
    "node:read",
    "query:unified",
    "work:read",
    "work:write",
)
PEOPLE = ("ada", "bert")


async def _as(
    stack: dict[str, Any],
    principal: str,
    scopes: tuple[str, ...],
    call: Callable[[Any], Awaitable[Any]],
) -> Any:
    from medulla import MedullaClient

    client = await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name=boot.TENANT_GRAPH,
        verified_context={
            "principal": principal,
            "agent_id": principal,
            "tenant": boot.TENANT,
            "audience": boot.AUDIENCE,
            "policy_version": boot.POLICY_VERSION,
            "roles": list(scopes),
            "scopes": list(scopes),
            "delegation": [],
        },
    )
    try:
        return await call(client)
    finally:
        await client.close()


async def _enroll(stack: dict[str, Any], signer_key: str) -> None:
    async def register(client: Any) -> None:
        for person in PEOPLE:
            await client.consensus.register_identity(
                person,
                "Agent",
                [],
                [f"tenant:{boot.TENANT}"],
                signer_id=boot.PROCESS_SUBJECT,
                signer_key=signer_key,
            )

    await _as(stack, boot.PROCESS_SUBJECT, ("security:admin",), register)


async def _forge(client: Any) -> Any:
    return await client.admin.audit_append(
        op="preferences.set",
        surface="http",
        params_sha256="a" * 64,
        status="reserved",
        request_id=uuid.uuid4().hex,
        audit_class="event",
    )


async def _entries(stack: dict[str, Any]) -> list[str]:
    async def read(client: Any) -> Any:
        return await client.admin.audit_list(chain="graph")

    scopes = (*boot.ROLES, "audit:operator")
    page = await _as(stack, boot.PROCESS_SUBJECT, scopes, read)
    return [str(record["event_line"]) for record in page["records"]]


# spec: ARBORA-OPS-R036.1
@pytest.mark.spec("ARBORA-OPS-R036.1")
def test_an_everyday_person_changes_things_and_the_entry_names_them() -> None:
    held: dict[str, Any] = {}
    with boot._booted_stack(
        before_serve=held.update, signer_grants=(f"tenant:{boot.TENANT}",)
    ) as stack:
        asyncio.run(_enroll(stack, held["signer_key"]))
        # Both use one idempotency key: neither may take the place of the other's entry.
        request_id = uuid.uuid4().hex
        for person in PEOPLE:
            token = held["issuer"].token(person, roles=EVERYDAY)
            boot._post_op_keyed(
                {**stack, "token": token},
                "preferences.set",
                {"value": {"theme": person}},
                **{"Idempotency-Key": request_id},
            )
        lines = [line for line in asyncio.run(_entries(stack)) if "preferences" in line]
        for person in PEOPLE:
            named = [line for line in lines if f"=actor={person};" in line]
            assert len(named) >= 2, json.dumps(lines, indent=1)
        # The person has no way to such an entry of their own.
        with pytest.raises(Exception, match="ACCESS_DENIED|PERMISSION|SCOPE"):
            asyncio.run(_as(stack, PEOPLE[0], EVERYDAY, _forge))
