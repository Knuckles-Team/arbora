"""One order to SCIM or the directory sync, over the port that the served host gives them.

``python -m tests.identity._provision_once disable NAME`` runs the sync, and
``… scim WHO CALLS`` sends a JSON list of ``[method, path, query, body]``. ``{id}`` in
a path is the person that the last answer named. ``… enable ID`` ends the word of a
directory about a person, as arbora does it for an administrator.
Only the directory is a stand-in. The process has the rights that an installation gives it,
so the administration of people is no right of its own (ARBORA-IDENTITY-R060).
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

import httpx

from arbora.core.settings import RuntimeConfig, load_config
from arbora.identity.directory_sync import SyncConfig, run_sync
from arbora.identity.ldap import DirectoryUser, LdapBindConfig
from arbora.identity.ports import (
    ending_tokens,
    engine_identity_admin,
    provisioning_port,
    scim_people,
    scim_ports_from_store,
    token_cutoffs,
)
from arbora.identity.scim_routes import scim_app
from arbora.mcp_server import bootstrap
from arbora.mcp_server.served_engine import EngineHandles
from arbora.security.anonymous import session_context
from arbora.security.key_cache import JwksCache
from arbora.security.role_rights import PERSON

_PEOPLE = "cn=people,dc=example,dc=org"


class Entries:
    """A directory in which one person is disabled and nine others are not."""

    def __init__(self, who: str) -> None:
        others = [DirectoryUser(f"other-{n}", (_PEOPLE,)) for n in range(9)]
        self._entries = [DirectoryUser(who, (_PEOPLE,), disabled=True), *others]

    def bind(self, _config: LdapBindConfig) -> None:
        return None

    def snapshot(self) -> list[DirectoryUser]:
        return self._entries


class Delivered:
    """The secret store with the credentials of two directories.

    The first belongs to the provider that people sign in with, the other to nobody.
    """

    def __init__(self, own: str) -> None:
        self._own = own

    def get(self, _name: str) -> str:
        return json.dumps({self._own: "tok-own", "two": "tok-two"})


def _port() -> tuple[Any, Any, dict[str, Any]]:
    load_config()
    config = RuntimeConfig()
    session = bootstrap._mint_process_session("http", JwksCache(config), config)
    handles = EngineHandles(config=config)
    bootstrap._wait_for_engine_materialization(handles.served())

    def process() -> dict[str, Any]:
        return dict(session_context(session))

    async def connect() -> Any:
        return await handles.connected(session)

    graph = str(session.graph)
    admin = ending_tokens(
        engine_identity_admin(graph, 60.0), token_cutoffs(connect, graph, process)
    )
    sync = provisioning_port(admin, connect, process, "sync")
    scim = provisioning_port(admin, connect, process, "scim")
    people = scim_people(connect, graph, process)
    delivered = Delivered(config.auth_idp_id)
    return sync, scim_ports_from_store(delivered, scim, people), process()


def _named(answer: Any) -> str:
    """The person whom an answer names, alone or as the only one of a list."""
    rows = answer.get("Resources", [answer])
    return str(rows[0].get("id") or "") if rows else ""


async def _sent(ports: Any, provider: str, calls: list[Any]) -> list[Any]:
    """The status and the body of each call, sent as this directory sends it."""
    answers, last = [], ""
    headers = {"Authorization": f"Bearer tok-{provider}"}
    transport = httpx.ASGITransport(app=scim_app(ports))
    name = RuntimeConfig().auth_idp_id if provider == "own" else provider
    address = f"https://arbora.example/{name}"
    async with httpx.AsyncClient(transport=transport, headers=headers) as client:
        for method, path, query, body in calls:
            answer = await client.request(
                method, address + path.format(id=last), params=query, json=body
            )
            read = answer.json() if answer.content else {}
            last = _named(read) or last
            answers.append([answer.status_code, read])
    return answers


async def _enabled(port: Any, person: str) -> Any:
    """The state that arbora answers, for the end of a directory's word."""
    request = {"principal_id": person, "status": "active", "directory_too": True}
    return dict(
        await port.identity(None, {}, "user", "set_status", request, expect="done")
    )


async def _obey(port: Any, ports: Any, order: str, *said: str) -> Any:
    if order == "scim":
        return await _sent(ports, said[0], json.loads(said[1]))
    bind = LdapBindConfig(host="ldap.example.org", port=636, bind_dn="cn=arbora")
    mapping = {_PEOPLE: [PERSON]}
    config = SyncConfig(
        bind=bind, mapping=mapping, same_names=True, max_deprovision_fraction=0.9
    )
    report = await run_sync(port, None, {}, Entries(said[0]), config)
    return report.deprovisioned


async def _commanded(port: Any, ports: Any, order: str, *said: str) -> Any:
    if order == "enable":
        return await _enabled(port, said[0])
    return await _obey(port, ports, order, *said)


if __name__ == "__main__":
    _provisioning, _ports, _process = _port()
    assert "identity:admin" not in _process["scopes"]
    print(json.dumps(asyncio.run(_commanded(_provisioning, _ports, *sys.argv[1:]))))
