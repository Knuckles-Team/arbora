"""The fleet endpoints and the capture of one server's pack surface (ARBORA-HOST-R038.11)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from arbora.core.settings import RuntimeConfig
from arbora.fleet.declarations import (
    RESOURCES_URI,
    entry_bytes,
    parse_declaration,
)

logger = logging.getLogger(__name__)


#: The per-request timeout of one child catalog capture.
CAPTURE_TIMEOUT_S = 60.0


_HTTP_TRANSPORTS = frozenset({"", "http", "streamable-http"})


@dataclass(frozen=True, slots=True)
class FleetEndpoint:
    """One configured fleet server: registry name and served MCP URL."""

    name: str
    url: str


def _endpoint(name: object, spec: object) -> FleetEndpoint | None:
    if not isinstance(name, str) or not isinstance(spec, dict):
        return None
    url = spec.get("url")
    transport = str(spec.get("transport") or spec.get("type") or "")
    if spec.get("disabled") or not isinstance(url, str):
        return None
    if not url.startswith(("http://", "https://")):
        return None
    if transport.replace("_", "-") not in _HTTP_TRANSPORTS:
        return None
    return FleetEndpoint(name=name, url=url)


def fleet_endpoints(
    raw: bytes, *, exclude: Collection[str] = ()
) -> tuple[FleetEndpoint, ...]:
    """Return every enabled streamable-HTTP server in an MCP config payload."""

    from arbora.fleet.mcp_catalog import parse_mcp_servers

    endpoints = (_endpoint(name, spec) for name, spec in parse_mcp_servers(raw).items())
    return tuple(
        sorted(
            (item for item in endpoints if item and item.name not in exclude),
            key=lambda item: item.name,
        )
    )


def configured_fleet_endpoints(
    *, exclude: Collection[str] = (), path: Path | None = None
) -> tuple[FleetEndpoint, ...]:
    """Read the deployment's MCP config; an absent file has no fleet."""

    from arbora.core.settings import mcp_config_path

    config = path or mcp_config_path()
    if not config.is_file():
        return ()
    return fleet_endpoints(config.read_bytes(), exclude=exclude)


def self_served_connectors() -> tuple[str, ...]:
    """The connectors Arbora serves in process; never fleet children."""

    from arbora.semantic_content import required_content_connectors

    return required_content_connectors()


def _resource_scheme(resource: Any) -> str:
    scheme, separator, _ = str(getattr(resource, "uri", "")).partition("://")
    return scheme if separator else ""


class _PackResourceSession:
    """A session view that lists only ConnectorPack-schemed resources.

    A fleet server may also serve live data resources. Those are not catalog
    content, so the capture never reads them.
    """

    def __init__(self, session: Any) -> None:
        self._session = session

    async def list_resources(self) -> list[Any]:
        from scion_sdk.pack_place import PACK_SCHEMES

        listed = await self._session.list_resources()
        kept = [
            resource
            for resource in listed
            if _resource_scheme(resource) in PACK_SCHEMES
            or str(getattr(resource, "uri", "")) == RESOURCES_URI
        ]
        # The catalog names a resource by its pack entry name and reads it by
        # that name. The declaration is served as ``connector-resources``; name
        # it by its URI so the relays read it by URI like every other resource.
        return [
            SimpleNamespace(
                uri=resource.uri,
                name=str(resource.uri),
                mimeType=getattr(resource, "mimeType", None),
                annotations=getattr(resource, "annotations", None),
            )
            if str(getattr(resource, "uri", "")) == RESOURCES_URI
            else resource
            for resource in kept
        ]

    async def read_resource(self, uri: str) -> str:
        return await self._session.read_resource(uri)


#: The connector SDK allows each caller 20 requests at once and 10 a second after them.
#: A capture stays below both, so no connector refuses it (ARBORA-FLEET-R041.12): the
#: release check of the same session counts against the same limit.
CAPTURE_BURST = 16
CAPTURE_REQUEST_INTERVAL_S = 0.11


class _PacedSession:
    """Sends the requests of one capture at once, as far as its connector allows."""

    def __init__(
        self,
        session: Any,
        interval_s: float = CAPTURE_REQUEST_INTERVAL_S,
        burst: int = CAPTURE_BURST,
    ) -> None:
        self._session = session
        self._interval_s = interval_s
        self._ahead_s = interval_s * (burst - 1)
        self._due = float("-inf")
        self._listed: tuple[Any, ...] | None = None
        self._bodies: dict[str, asyncio.Task[str]] = {}

    def __getattr__(self, name: str) -> Any:
        import inspect

        target = getattr(self._session, name)
        if not inspect.iscoroutinefunction(target):
            return target

        async def paced(*args: Any, **kwargs: Any) -> Any:
            await self._turn()
            return await target(*args, **kwargs)

        return paced

    async def _turn(self) -> None:
        now = time.monotonic()
        wait = self._due - self._ahead_s - now
        self._due = max(self._due, now) + self._interval_s
        if wait > 0:
            await asyncio.sleep(wait)

    async def list_resources(self) -> tuple[Any, ...]:
        """The resources, listed once; the bodies that a pack takes are read at once."""
        if self._listed is None:
            await self._turn()
            self._listed = tuple(await self._session.list_resources())
            for uri in filter(_in_pack, (str(r.uri) for r in self._listed)):
                self._bodies.setdefault(uri, asyncio.create_task(self._read(uri)))
        return self._listed

    async def _read(self, uri: str) -> str:
        await self._turn()
        return str(await self._session.read_resource(uri))

    async def read_resource(self, uri: str) -> str:
        return await self._begun(uri)

    def _begun(self, uri: str) -> asyncio.Task[str]:
        if uri not in self._bodies:
            self._bodies[uri] = asyncio.create_task(self._read(uri))
        return self._bodies[uri]

    async def aclose(self) -> None:
        """End what a refused capture left open."""
        for task in self._bodies.values():
            task.cancel()
        await asyncio.gather(*self._bodies.values(), return_exceptions=True)


def _in_pack(uri: str) -> bool:
    """Whether a capture reads this resource: one of the pack, or the file of a skill."""
    from scion_sdk.pack_place import PACK_SCHEMES

    scheme, _, path = uri.partition("://")
    if scheme == "skill":
        return path.count("/") == 1 and path.endswith("/SKILL.md")
    return scheme in PACK_SCHEMES or uri == RESOURCES_URI


def _capture_kinds() -> tuple[Any, ...]:
    from scion_sdk.artifacts.prompts import PromptArtifactKind
    from scion_sdk.artifacts.resources import ResourceArtifactKind
    from scion_sdk.artifacts.skills import SkillArtifactKind
    from scion_sdk.artifacts.tools import ToolArtifactKind

    class PackResourceKind(ResourceArtifactKind):
        async def list_entries(self, session: Any, server: Any) -> Any:
            # The view implements the McpSession reads by duck typing.
            view = cast(Any, _PackResourceSession(session))
            return await super().list_entries(view, server)

    return (
        ToolArtifactKind(),
        SkillArtifactKind(),
        PromptArtifactKind(),
        PackResourceKind(),
    )


def pack_declaration(connector: str, pack: Any) -> Mapping[str, Any] | None:
    """The pack's ``connector://resources`` declaration, when it has a readable one."""

    for entry in pack.archive.entries:
        if str(getattr(entry, "uri", "")) == RESOURCES_URI:
            try:
                return parse_declaration(entry_bytes(pack.archive, entry))
            except (ValueError, TypeError) as exc:
                logger.warning("%s: unreadable %s: %s", connector, RESOURCES_URI, exc)
            break
    return None


def _child_auth(config: RuntimeConfig) -> Any:
    """Arbora's login and the listener key for a child, as the multiplexer sends them."""

    from arbora.fleet.listener_key import keyed_auth
    from arbora.security.client_credentials import child_auth

    return keyed_auth(child_auth(None, config), config)


class OtherReleaseServed(RuntimeError):
    """The session of a capture serves another release than the proven one."""

    @property
    def served(self) -> str:
        """The evidence that the session served instead."""
        return str(self.args[1])


async def _require_release(name: str, session: Any, evidence: str) -> None:
    from arbora.fleet.release_proof import read_evidence

    served = await read_evidence(name, session) if evidence else ""
    if served != evidence:
        raise OtherReleaseServed(name, served)


async def capture_server_pack(
    endpoint: FleetEndpoint, *, auth: Any = None, evidence: str = ""
) -> Any:
    """Capture one live fleet server's catalog as a ConnectorPack.

    ``evidence`` is the release evidence that is proven already. The session of the
    capture must serve the same, else it raises :class:`OtherReleaseServed`.
    """

    from scion_sdk.artifacts.pack import build_content_pack
    from scion_sdk.ports.session import TransportEndpoint
    from scion_sdk.transports.mcp import McpTransport

    # release-gate: covered by arbora.fleet.onboarding.FleetOnboarding._captured
    transport_endpoint = TransportEndpoint(
        url=endpoint.url, timeout_seconds=CAPTURE_TIMEOUT_S, auth=auth
    )
    async with McpTransport().session(transport_endpoint) as session:
        await _require_release(endpoint.name, session, evidence)
        async with contextlib.aclosing(_PacedSession(session)) as paced:
            return await build_content_pack(
                cast(Any, paced), connector=endpoint.name, kinds=_capture_kinds()
            )


@contextlib.asynccontextmanager
async def open_release_session(
    endpoint: FleetEndpoint, *, auth: Any = None
) -> AsyncIterator[Any]:
    """One live session to a fleet server, over which its release is verified.

    The release gate reads ``connector://release`` through this session before
    the pack is captured (ARBORA-HOST-R037.3).
    """

    # release-gate: covered by arbora.fleet.onboarding.FleetOnboarding._verified_release

    from scion_sdk.ports.session import TransportEndpoint
    from scion_sdk.transports.mcp import McpTransport

    transport_endpoint = TransportEndpoint(
        url=endpoint.url, timeout_seconds=CAPTURE_TIMEOUT_S, auth=auth
    )
    async with McpTransport().session(transport_endpoint) as session:
        yield session
