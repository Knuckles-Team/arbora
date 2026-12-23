"""An ordinary person reads their own identity records from a real engine (ARBORA-IDENTITY-R018)."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.errors import EngineRefusal
from arbora.api.ops import engine_calls, identity
from arbora.identity.engine_admin import EngineIdentityAdmin
from tests.access.test_approval_decision_real_engine import Runtime, _prepare
from tests.fleet.test_run_pause_real_engine import _engine_process
from tests.test_real_boot import (
    HEAVY_BOOT_TEST_TIMEOUT_S,
    PROCESS_SUBJECT,
    TENANT,
    TENANT_GRAPH,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-IDENTITY-R018.2", "ARBORA-IDENTITY-R018.3"),
]

SELF = "identity:self"


async def _person(runtime: Runtime, name: str) -> str:
    """A new directory person with one API key, made by an administrator."""
    admin = EngineIdentityAdmin(graph=TENANT_GRAPH)
    claims = runtime.claims(PROCESS_SUBJECT, ["identity:admin"])
    async with runtime.as_principal(PROCESS_SUBJECT, "identity:admin") as client:

        async def send(family: str, op: str, request: Any, expect: str) -> Any:
            return await admin.identity(
                client, claims, family, op, request, expect=expect
            )

        role = {"role_id": "reader", "name": "reader", "scopes": [SELF]}
        await send("access", "upsert_role", {**role, "graph_grants": []}, "done")
        made = await send(
            "user",
            "create",
            {"username": name, "roles": ["reader"], "groups": [], "kind": "human"},
            "principal",
        )
        await send(
            "token",
            "issue_api_key_admin",
            {
                "key_id": f"key-{name}",
                "principal_id": made["principal_id"],
                "scopes": [SELF],
                "secret": uuid.uuid4().hex + uuid.uuid4().hex,
                "ttl_ms": 3_600_000,
            },
            "done",
        )
    return str(made["principal_id"])


async def _scenario(stack: dict[str, Any]) -> None:
    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    people = {name: await _person(runtime, name) for name in ("ann", "ben")}

    for name, principal in people.items():
        async with runtime.as_principal(principal, SELF) as client:
            claims = runtime.claims(principal, [SELF])
            context = SimpleNamespace(
                caller=SimpleNamespace(
                    principal=principal,
                    tenant=TENANT,
                    engine_claims=claims,
                    effective_scopes=frozenset({SELF}),
                ),
                client=client,
                service_identity=False,
                operation_services=SimpleNamespace(runtime=runtime),
                services={},
            )
            # The engine answers a directory read to no ordinary person.
            body = {"family": "user", "op": "get", "request": {"id": principal}}
            with pytest.raises(EngineRefusal):
                await engine_calls.engine_send(context, "Identity", {"op": body})

            async def read(handler: Any, params: dict[str, Any], at: Any = context):
                return (await handler(at, params, None))["value"]

            user = (await read(identity.handle_self_get, {}))["user"]
            assert (user["principal_id"], user["username"]) == (principal, name)
            sessions = await read(identity.handle_self_sessions_list, {})
            assert sessions == {"sessions": []}
            keys = (await read(identity.handle_self_api_keys_list, {}))["api_keys"]
            assert [key["key_id"] for key in keys] == [f"key-{name}"]
            assert keys[0]["scopes"] == [SELF]
            page = {"limit": 10, "cursor": None}
            clients = await read(identity.handle_clients_list, page)
            assert clients == {"clients": [], "next_cursor": None}


def test_a_person_with_only_the_self_scope_reads_their_own_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def graph(_context: Any) -> str:
        return TENANT_GRAPH

    monkeypatch.setattr(engine_calls, "caller_dispatch_graph", graph)
    with _engine_process() as stack:
        asyncio.run(_scenario(stack))
