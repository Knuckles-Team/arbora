"""Runs of the directory sync beside a served arbora, for one person's administrator role.

``python -m tests.identity._sync_once <user name> <in|out> [unstated]`` stands in for the LDAPS server
only: the sync, the administration port and the engine are the real ones. The person is an
ordinary member and in the group of the administrators, or in no mapped group any more.
``unstated``: the operator did not say that the provider names people as the directory does.
"""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import asdict

from arbora.identity.directory_sync import SyncConfig, _existing, run_sync
from arbora.identity.ldap import DirectoryUser, LdapBindConfig
from arbora.identity_cli import command_environment
from arbora.security.role_rights import ADMINISTRATOR, PERSON

_PEOPLE = "cn=people,dc=example,dc=org"
_ADMINS = "cn=admins,dc=example,dc=org"


def _others() -> list[DirectoryUser]:
    return [DirectoryUser(f"other-{n}", (_PEOPLE,)) for n in range(9)]


class Entries:
    """A directory with the person and nine others, who are in an ordinary group."""

    def __init__(self, who: str, groups: tuple[str, ...]) -> None:
        self._entries = [DirectoryUser(who, groups), *_others()]

    def bind(self, _config: LdapBindConfig) -> None:
        return None

    def snapshot(self) -> list[DirectoryUser]:
        return self._entries


async def _sync(who: str, state: str, names: str = "") -> dict[str, object]:
    env = command_environment("setup")
    port, claims = env.admin, env.claims
    bind = LdapBindConfig(host="ldap.example.org", port=636, bind_dn="cn=arbora")
    mapping = {_PEOPLE: [PERSON], _ADMINS: [ADMINISTRATOR]}
    directory = Entries(who, (_PEOPLE, _ADMINS) if state == "in" else ())
    config = SyncConfig(bind=bind, mapping=mapping, same_names=names != "unstated")
    report = await run_sync(port, None, claims, directory, config)
    roles = (await _existing(port, None, claims))[who]["roles"]
    return {"roles": sorted(roles), **asdict(report)}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(_sync(*sys.argv[1:4]))))
