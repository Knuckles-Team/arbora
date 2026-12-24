"""Who changes a server that arbora itself registered, asked of the real engine.

ARBORA-FLEET-R028: an administrator does, and arbora sends the change as its own process. For an
ordinary person, and for somebody who holds every right of an administrator but the one this
change asks for, arbora does not lend its own, and the engine refuses. The people hold exactly
the rights and the graph grants that arbora's setup writes for their roles.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import operator_surface
from arbora.api.ops.registry_factory import get_registry
from arbora.identity.engine_admin import EngineIdentityAdmin
from arbora.identity.installation import ROLE_GRANTS, role_scopes, tenant_role
from arbora.security.role_rights import ADMINISTRATOR, PERSON
from tests import test_real_boot as boot

pytestmark = boot.pytestmark

OWNERS_RIGHT = "admin:fleet-catalog"
MOVED = "http://127.0.0.1:9/mcp"
RIGHTS = role_scopes(get_registry())
#: An administrator but for the one right.
ALMOST = "almost-administrator"
ROLES = {
    PERSON: RIGHTS[PERSON],
    ADMINISTRATOR: RIGHTS[ADMINISTRATOR],
    ALMOST: tuple(r for r in RIGHTS[ADMINISTRATOR] if r != OWNERS_RIGHT),
}
PEOPLE = {"ada": ADMINISTRATOR, "bert": PERSON, "carl": ALMOST}


async def _set_up(client: Any) -> None:
    """The roles as arbora's setup writes them, and one person of each."""
    admin = EngineIdentityAdmin(graph=boot.TENANT_GRAPH)
    claims = _claims(boot.PROCESS_SUBJECT, ("identity:admin",))

    async def send(family: str, op: str, request: Any, expect: str = "done") -> None:
        await admin.identity(client, claims, family, op, request, expect=expect)

    for role, scopes in ROLES.items():
        written = ADMINISTRATOR if role == ALMOST else role
        grants = [dict(grant) for grant in ROLE_GRANTS.get(written, ())]
        request = {"role_id": role, "name": role, "scopes": sorted(scopes)}
        await send("access", "upsert_role", {**request, "graph_grants": grants})
    for person, role in PEOPLE.items():
        user = {"username": person, "principal_id": f"usr:{person}", "kind": "human"}
        await send("user", "create", user, "principal")
        for held in (role, tenant_role(boot.TENANT)):
            change = {"principal_id": f"usr:{person}", "role_id": held, "change": "add"}
            await send("access", "change_user_role", change)


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    with boot._booted_stack() as booted:
        asyncio.run(_as(booted, boot.PROCESS_SUBJECT, ("identity:admin",), _set_up))
        yield booted


def _claims(principal: str, scopes: tuple[str, ...]) -> dict[str, Any]:
    return {
        "principal": principal,
        "agent_id": principal,
        "tenant": boot.TENANT,
        "audience": boot.AUDIENCE,
        "policy_version": boot.POLICY_VERSION,
        "roles": list(scopes),
        "scopes": list(scopes),
        "delegation": [],
    }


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
        verified_context=_claims(principal, scopes),
    )
    try:
        return await call(client)
    finally:
        await client.close()


def _operation(
    stack: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    person: str,
    op_id: str,
    params: dict[str, Any],
) -> Any:
    """The operation as its handler runs it after admission, on the person's connection."""

    async def run(client: Any) -> Any:
        from medulla.generated import send_by_id

        async def on(client: Any, method: str, request: Any) -> Any:
            answer = await send_by_id(client, method, request, boot.TENANT_GRAPH)
            return getattr(answer, "payload", answer)

        async def send(_context: Any, method: str, request: Any, **_more: Any) -> Any:
            return await on(client, method, request)

        async def by_process(
            _context: Any, method: str, request: Any, *, scope: str, **_more: Any
        ) -> Any:
            return await _as(
                stack,
                boot.PROCESS_SUBJECT,
                (scope,),
                lambda process: on(process, method, request),
            )

        monkeypatch.setattr(operator_surface, "engine_send", send)
        monkeypatch.setattr(operator_surface, "engine_send_as_process", by_process)
        caller = SimpleNamespace(effective_scopes=frozenset(rights))
        op: Any = SimpleNamespace(id=op_id)
        return await operator_surface.handle_server(
            SimpleNamespace(caller=caller), params, op
        )

    rights = ROLES[PEOPLE[person]]
    return asyncio.run(_as(stack, f"usr:{person}", rights, run))


def _changes() -> list[tuple[str, dict[str, Any]]]:
    name = boot.CONNECTOR
    return [
        ("fleet.servers.update", {"name": name, "config": {"url": MOVED}}),
        ("fleet.servers.remove", {"name": name}),
    ]


@pytest.mark.spec("ARBORA-FLEET-R028")
@pytest.mark.parametrize("person", ["bert", "carl"])
def test_nobody_else_changes_a_server_that_arbora_registered(
    stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch, person: str
) -> None:
    from medulla import EngineResponseError

    def row() -> dict[str, Any]:
        read = ("fleet.servers.config.get", {"name": boot.CONNECTOR})
        value = _operation(stack, monkeypatch, "ada", *read)["value"]
        return {k: value[k] for k in ("url", "transport", "resources", "desired")}

    before = row()
    assert before["url"] != MOVED
    for op_id, params in _changes():
        with pytest.raises(
            (EngineResponseError, OperationRefused),
            match="ACCESS_DENIED|NOT_FOUND|does not exist",
        ):
            _operation(stack, monkeypatch, person, op_id, params)
        assert row() == before


@pytest.mark.spec("ARBORA-FLEET-R028")
def test_an_administrator_changes_a_server_that_arbora_registered(
    stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    read = ("fleet.servers.config.get", {"name": boot.CONNECTOR})
    moved, removed = _changes()
    _operation(stack, monkeypatch, "ada", *moved)
    assert _operation(stack, monkeypatch, "ada", *read)["value"]["url"] == MOVED
    _operation(stack, monkeypatch, "ada", *removed)
    value = _operation(stack, monkeypatch, "ada", *read)["value"]
    assert value["desired"] == "disabled"
