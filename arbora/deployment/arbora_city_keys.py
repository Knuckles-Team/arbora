"""The listener keys of one arbora-city run (ARBORA-DEPLOY-R019.27).

``up`` starts its connectors on loopback ports, which every account of the machine can
reach. So it makes one key for each connector and lives with it as long as the run. The
connector gets the key in its environment, and arbora gets it under a setting that the
connector's entry of the fleet file names. A key is in no file, no command line, no log and
no answer. It ends with the processes that hold it.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import subprocess  # nosec B404 - fixed argv, no shell
import sys
from collections.abc import Iterable, Mapping
from typing import Any

from scion_sdk.mcp.listener_key import LISTENER_KEY_SETTING

from arbora.core.own_python import python_command
from arbora.deployment.arbora_city_fleet import FixtureEntry, load_arbora_city_profile

__all__ = ["ListenerKeys", "servers_in_fixture_mode"]

_SETTING = "ARBORA_CITY_LISTENER_KEY_"
_KEY_BYTES = 32
#: The check reads one short answer from each fixture connector.
CHECK_LIMIT_S = 120.0
_ANSWER_LIMIT_S = 30.0


class ListenerKeys:
    """One key for each connector of a run; its text form shows none."""

    def __init__(self, servers: Iterable[str]) -> None:
        self._settings = {
            server: f"{_SETTING}{number}" for number, server in enumerate(servers, 1)
        }
        self._keys = {
            server: secrets.token_urlsafe(_KEY_BYTES) for server in self._settings
        }

    def reference(self, server: str) -> str:
        """What the entry of the fleet file says: the name of the setting, never the key."""
        return f"env://{self._settings[server]}"

    def for_connector(self, server: str) -> dict[str, str]:
        """The setting that makes the connector refuse every request without its key."""
        return {LISTENER_KEY_SETTING: self._keys[server]}

    def for_arbora(self) -> dict[str, str]:
        """The settings of the arbora processes of this run."""
        return {self._settings[server]: key for server, key in self._keys.items()}


def servers_in_fixture_mode(environment: Mapping[str, str]) -> frozenset[str]:
    """The fixture connectors that answer in fixture mode, read by an own process.

    That process has the settings of arbora, so it opens a connector as arbora does.
    """
    done = subprocess.run(  # nosec B603 - fixed argv, no shell
        python_command("-m", __name__),
        env=dict(environment),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        timeout=CHECK_LIMIT_S,
        check=False,
    )
    return frozenset(json.loads(done.stdout)) if done.returncode == 0 else frozenset()


async def _is_in_fixture_mode(url: str, auth: Any) -> bool:
    from fastmcp import Client

    # release-gate: a read of a running loopback fixture connector; it launches nothing
    async with asyncio.timeout(_ANSWER_LIMIT_S), Client(url, auth=auth) as client:
        reply = await client.call_tool("describe_role", {})
    return (reply.meta or {}).get("fixture_mode") is True


async def _answers(entries: Iterable[FixtureEntry]) -> list[str]:
    from arbora.core.settings import RuntimeConfig
    from arbora.fleet.configured_fleet import install_fleet_file
    from arbora.fleet.listener_key import keyed_auth
    from arbora.fleet.onboarding_capture import configured_fleet_endpoints

    config = RuntimeConfig()
    install_fleet_file(config.mcp_http_allowed_private_hosts)
    urls = {endpoint.name: endpoint.url for endpoint in configured_fleet_endpoints()}
    names = [entry.server for entry in entries if entry.server in urls]
    found = await asyncio.gather(
        *(_is_in_fixture_mode(urls[n], keyed_auth(None, config)) for n in names),
        return_exceptions=True,
    )
    for name, answer in zip(names, found, strict=True):
        if isinstance(answer, BaseException):
            print(f"{name}: {type(answer).__name__}: {answer}", file=sys.stderr)
    return [name for name, answer in zip(names, found, strict=True) if answer is True]


if __name__ == "__main__":
    print(json.dumps(asyncio.run(_answers(load_arbora_city_profile().entries))))
