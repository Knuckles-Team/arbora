"""One order to SCIM or the directory sync, over the port that the served host gives them.

``python -m tests.identity._provision_once <disable NAME|create NAME SUBJECT|remove ID>``.
Only the directory is a stand-in. The process has the rights that an installation gives it,
so the administration of people is no right of its own (ARBORA-IDENTITY-R060).
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from arbora.core.settings import RuntimeConfig, load_config
from arbora.identity.directory_sync import SyncConfig, run_sync
from arbora.identity.host_services import EngineScimIdentity
from arbora.identity.ldap import DirectoryUser, LdapBindConfig
from arbora.identity.ports import (
    ending_tokens,
    engine_identity_admin,
    provisioning_port,
    token_cutoffs,
)
from arbora.identity.scim import ScimUser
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


def _port() -> tuple[Any, dict[str, Any]]:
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
    return provisioning_port(admin, connect, process), process()


async def _obey(port: Any, order: str, *said: str) -> Any:
    scim = EngineScimIdentity(port, RuntimeConfig().auth_idp_id)
    if order == "create":
        return await scim.create_user(ScimUser(said[0], external_id=said[1]))
    if order == "remove":
        return await scim.deactivate_user(said[0])
    bind = LdapBindConfig(host="ldap.example.org", port=636, bind_dn="cn=arbora")
    mapping = {_PEOPLE: [PERSON]}
    config = SyncConfig(
        bind=bind, mapping=mapping, same_names=True, max_deprovision_fraction=0.9
    )
    report = await run_sync(port, None, {}, Entries(said[0]), config)
    return report.deprovisioned


if __name__ == "__main__":
    _provisioning, _process = _port()
    assert "identity:admin" not in _process["scopes"]
    print(json.dumps(asyncio.run(_obey(_provisioning, *sys.argv[1:]))))
