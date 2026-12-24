"""Import arbora's own packs when the store lacks them (ARBORA-FLEET-R078).

The verified catalog is composed only on arbora's own current packs. An empty store has
none, and an engine cannot read the ones that an older engine wrote. A start imports
them itself, off the serving path, so no deployment step has to run first.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from arbora.core.environment import inherited_environment
from arbora.core.own_python import installed_only, python_command
from arbora.semantic_content import (
    ContentProvider,
    default_content_providers,
    read_pack_status,
)

logger = logging.getLogger(__name__)

__all__ = ["import_missing_own_packs", "own_served_url"]

#: The variables that a build process keeps: where programs, homes and modules are.
CHILD_ENVIRONMENT = ("PATH", "HOME", "TMPDIR", "LANG", "PYTHONPATH", "VIRTUAL_ENV")


async def _at_once() -> None:
    return None


def own_served_url(host: Any, port: Any) -> str:
    """Where arbora serves its own MCP surface: the configured URL, else this process.

    An address that listens on every interface is reached over loopback.
    """
    from arbora.fleet.onboarding_service import configured_served_url

    name = str(host or "")
    if name in ("", "0.0.0.0", "::"):  # nosec B104 - compared, never bound
        name = "127.0.0.1"
    elif ":" in name:
        name = f"[{name}]"
    return configured_served_url() or f"http://{name}:{port}/mcp"


async def _missing(engine: Any, session: Any, connectors: Sequence[str]) -> list[str]:
    from medulla.generated.connector_pack import ConnectorPackStatusRequest

    from arbora.security.anonymous import session_context
    from arbora.semantic_provisioning import bind_session_graph

    tenant_id = str(session_context(session)["tenant"])
    graph = str(session.graph)
    client = engine.graph_compute.for_graph(graph).async_client
    found = []
    for connector in connectors:
        request = ConnectorPackStatusRequest(connector=connector, tenant_id=tenant_id)
        with bind_session_graph(graph):
            status = await read_pack_status(client, request, graph)
        if getattr(status, "head", None) is None:
            found.append(connector)
    return found


def build_own_pack(connector: str) -> Any:
    """Build the pack of one installed content connector; runs in a child process."""
    from scion_sdk.artifacts.pack import build_connector_content_pack

    from arbora.content import content_providers

    for provider in content_providers():
        content = provider()
        if content.connector == connector:
            return asyncio.run(build_connector_content_pack(content))
    raise LookupError(f"{connector} declares no installed content")


def _handed_over() -> Any:
    """The form in which the child hands a pack over: JSON, which runs no code."""
    from pydantic import ConfigDict, TypeAdapter, create_model
    from scion_sdk.artifacts.pack import CapturedConnectorPack

    as_text = ConfigDict(ser_json_bytes="base64", val_json_bytes="base64")
    fields: Any = {"pack": (CapturedConnectorPack, ...)}
    return TypeAdapter(create_model("HandedOver", __config__=as_text, **fields))


def _child_environment() -> dict[str, str]:
    """What a build needs to start, and nothing else: no secret and no setting."""
    inherited = inherited_environment()
    kept = {name: inherited[name] for name in CHILD_ENVIRONMENT if name in inherited}
    return installed_only(kept)


async def _build_in_child(connector: str) -> Any:
    child = await asyncio.create_subprocess_exec(
        *python_command("-m", "arbora.mcp_server.own_packs", connector),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        env=_child_environment(),
    )
    try:
        built, _ = await child.communicate()
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()
    if child.returncode:
        raise RuntimeError(f"the pack of {connector} is not built, see the log")
    return _handed_over().validate_json(built).pack


class _OwnPackBuilder:
    """Builds all own packs at once, each in a process of its own.

    Hashing and parsing hundreds of skills is pure computing. In this process it
    would take turns with the handshakes and imports of the whole fleet.
    """

    def __init__(self, connectors: Sequence[str]) -> None:
        self._builds = {
            name: asyncio.create_task(_build_in_child(name)) for name in connectors
        }

    async def __call__(self, content: Any) -> Any:
        return await self._builds[content.connector]

    async def close(self) -> None:
        for build in self._builds.values():
            build.cancel()
        await asyncio.gather(*self._builds.values(), return_exceptions=True)


async def import_missing_own_packs(
    *,
    engine: Any,
    session: Any,
    action_policies: Any,
    served_url: str,
    before: Callable[[], object] = lambda: None,
    connectors_first: Callable[[], Awaitable[None]] = _at_once,
    keep: Callable[[Any], object] = lambda _archive: None,
    providers: Sequence[ContentProvider] | None = None,
) -> tuple[str, ...]:
    """Import the own packs that the store lacks; returns their names.

    ``before`` is called when there is something to import: the import takes
    longest of all, and no connector needs arbora's own content to be found and used.
    ``connectors_first`` waits until the connectors are in. The engine takes one import
    after the other, and each own pack takes as long as many connectors do. The packs
    are built meanwhile.
    ``keep`` gets the archive of each pack, so the catalog need not read it back.
    A failure is raised, so the warm-up tries again. A pack with a head is left alone:
    a new release of it is still the deployment step's work.
    """
    from arbora.api.contracts import decide_pack_imports, pack_import_authority
    from arbora.semantic_provisioning import provision_semantic_content

    chosen = tuple(providers or default_content_providers())
    names = [provider().connector for provider in chosen]
    missing = await _missing(engine, session, names)
    if not missing:
        return ()
    before()
    logger.info("importing arbora's own packs: %s", ", ".join(missing))
    builder = _OwnPackBuilder(names)

    async def build(content: Any) -> Any:
        pack = await builder(content)
        keep(pack.archive)
        await connectors_first()
        return pack

    try:
        await provision_semantic_content(
            engine=engine,
            session=session,
            served_url=served_url,
            action_policies=action_policies,
            pack_import_authority=pack_import_authority,
            providers=chosen,
            build=build,
            decide=lambda connectors: decide_pack_imports(
                engine,
                session.with_graph(str(session.graph)),
                connectors,
                action_policies=action_policies,
            ),
        )
    finally:
        await builder.close()
    return tuple(missing)


def _build_for_parent(connector: str) -> None:
    """Hand the pack over on the standard output; everything else goes to the log."""
    with os.fdopen(os.dup(1), "wb") as parent:
        os.dup2(2, 1)
        handover = _handed_over()
        pack = handover.validate_python({"pack": build_own_pack(connector)})
        parent.write(handover.dump_json(pack, by_alias=True))


if __name__ == "__main__":
    _build_for_parent(sys.argv[1])
