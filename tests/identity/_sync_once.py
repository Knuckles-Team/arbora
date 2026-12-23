"""One run of the directory sync beside a served arbora that takes a person's admin roles.

``python -m tests.identity._sync_once <user name>`` stands in for the LDAPS server only:
the sync, the administration port and the engine are the real ones.
"""

from __future__ import annotations

import asyncio
import json
import sys

from arbora.identity.directory_sync import SyncConfig, _existing, run_sync
from arbora.identity.ldap import DirectoryUser, LdapBindConfig
from arbora.identity_cli import command_environment

_GROUP = "cn=people,dc=example,dc=org"


class OnePerson:
    """A directory with one entry."""

    def __init__(self, who: str) -> None:
        self._who = who

    def bind(self, _config: LdapBindConfig) -> None:
        return None

    def snapshot(self) -> list[DirectoryUser]:
        return [DirectoryUser(username=self._who, group_dns=(_GROUP,))]


async def _sync(who: str) -> dict[str, list[str]]:
    env = command_environment("setup")
    port, claims = env.admin, env.claims
    before = sorted((await _existing(port, None, claims))[who]["roles"])
    kept = [role for role in before if "admin" not in role]
    bind = LdapBindConfig(host="ldap.example.org", bind_dn="cn=arbora")
    config = SyncConfig(bind=bind, mapping={_GROUP: kept})
    await run_sync(port, None, claims, OnePerson(who), config)
    after = sorted((await _existing(port, None, claims))[who]["roles"])
    return {"before": before, "after": after}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(_sync(sys.argv[1]))))
