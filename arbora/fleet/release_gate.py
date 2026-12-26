"""The one gate every connector launch and attach passes (ARBORA-HOST-R037.3).

A connector's integrity is a pinned digest set that arbora records from the
package index (``ARBORA-HOST-R037.1``) and the connector SDK verifies
(``verify_release``). This module joins the two behind one function so no launch
path decides for itself: :meth:`ReleaseGate.admit` records the release the
connector serves when it is not yet recorded, then verifies the installed
content digest against the pin and raises the SDK's typed refusal on any
mismatch. Recording comes first because the pin must exist before the first
verify; a connector whose version the package index does not publish gets no
pin and is refused with ``RELEASE_PIN_MISSING``.

Every site that starts a connector or opens a session to one calls
:func:`admit_release` before it imports a pack or makes a tool call. The
architecture test ``tests/architecture/test_release_gate_chokepoint.py``
enumerates those sites from the source, so a new one cannot skip the gate.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from scion_sdk.manifest.release_digest import ReleaseDigestError, read_release_evidence
from scion_sdk.ports.release_pins import ReleasePins
from scion_sdk.runner.errors import ReleaseVerificationError
from scion_sdk.runner.provisioning import verify_release

from arbora.fleet.release_record import RecordSender, SourceIndexer
from arbora.fleet.server_registry import note_proven_package, note_record_refusal

logger = logging.getLogger(__name__)

__all__ = [
    "RELEASE_URI",
    "ReleaseGate",
    "ReleaseRecording",
    "admit_release",
    "install_release_gate",
    "installed_gate",
    "release_view",
]

RELEASE_URI = "connector://release"


class ReleaseRecording(Protocol):
    """Records the release a connector serves (``ReleaseRecorder``)."""

    async def check(self, served: Any, connector: str) -> frozenset[str]: ...

    async def record(
        self, served: Any, send: RecordSender, source_index: SourceIndexer
    ) -> Mapping[str, Any]: ...


def _joined_text(blocks: Any) -> str:
    texts = [getattr(block, "text", None) for block in blocks]
    if not texts or not all(isinstance(text, str) for text in texts):
        raise ReleaseDigestError("release evidence has no text content")
    return "".join(text for text in texts if isinstance(text, str))


class _ReleaseView:
    """The two MCP reads verification needs, over an MCP client or a fastmcp session."""

    def __init__(self, session: Any) -> None:
        self._session = session

    async def list_resources(self) -> Sequence[Any]:
        listed = await self._session.list_resources()
        return list(getattr(listed, "resources", listed))

    async def read_resource(self, uri: str) -> str:
        result = await self._session.read_resource(uri)
        if isinstance(result, str):
            return result
        return _joined_text(getattr(result, "contents", result))


def release_view(session: Any) -> Any:
    """``session`` as the read-only view :func:`verify_release` takes."""
    return _ReleaseView(session)


@dataclass(frozen=True, slots=True)
class _Published(ReleasePins):
    """The digests of a release that arbora has just read from the package index."""

    digests: frozenset[str]

    async def pinned_digests(self, _distribution: str, _version: str) -> frozenset[str]:
        return self.digests


@dataclass(frozen=True, slots=True)
class ReleaseGate:
    """Record, then verify, the release one connector session serves."""

    recorder: ReleaseRecording
    send: RecordSender
    source_index: SourceIndexer
    pins: ReleasePins

    async def prove(self, session: Any, connector: str) -> Mapping[str, Any]:
        """The check of a configured connector, which writes nothing (ARBORA-HOST-R037.4).

        The recorded digest is asked first, and where there is one it alone decides. Only
        a release that arbora meets for the first time is fetched from the package index
        (ARBORA-FLEET-R101.27). The engine records that one after the onboarding pass.
        """
        view = release_view(session)
        served = await self._served(view)
        if served is not None:
            refuse_other_package(connector, served.distribution)
        try:
            await verify_release(view, connector, self.pins)
        except ReleaseVerificationError as refusal:
            if refusal.code != "RELEASE_PIN_MISSING":
                raise
            digests = await self.recorder.check(served, connector)
            await verify_release(view, connector, _Published(digests))
            _note_package(connector, served)
            return self._report("published", served)
        note_record_refusal(connector)
        _note_package(connector, served)
        return self._report("recorded", served)

    @staticmethod
    def _report(state: str, served: Any) -> Mapping[str, Any]:
        version = getattr(served, "version", "")
        return {"state": state, "version": version, "verified": True}

    async def admit(self, session: Any, connector: str) -> Mapping[str, Any]:
        """Admit the connector behind ``session`` or raise ``ReleaseVerificationError``.

        The report is the recording outcome; verification has no soft outcome.
        """
        view = release_view(session)
        report: Mapping[str, Any] = {"state": "unreported"}
        served = await self._served(view)
        if served is not None:
            refuse_other_package(connector, served.distribution)
            report = await self.recorder.record(served, self.send, self.source_index)
            told = (report.get("code"), report.get("detail"))
            note_record_refusal(connector, ": ".join(filter(None, told)))
        await verify_release(view, connector, self.pins)
        _note_package(connector, served)
        version = getattr(served, "version", "")
        return {**report, "version": version, "verified": True}

    @staticmethod
    async def _served(view: _ReleaseView) -> Any:
        """The evidence the connector serves, or ``None`` when it serves none or bad evidence.

        ``verify_release`` refuses both with their own typed codes.
        """
        listed = await view.list_resources()
        if RELEASE_URI not in {str(getattr(r, "uri", "")) for r in listed}:
            return None
        try:
            return read_release_evidence(await view.read_resource(RELEASE_URI))
        except ReleaseDigestError:
            return None


def _note_package(connector: str, served: Any) -> None:
    """Keep which package the connector is; only its verified release says so."""
    if served is not None:
        note_proven_package(connector, served.distribution)


def refuse_other_package(connector: str, distribution: str) -> None:
    """Refuse a server that serves the release of another package than it is registered for.

    The registration names the package when the manifest made it a connector
    (ARBORA-FLEET-R101.17). A valid release of some other package is no proof for it.
    """
    from arbora.fleet.server_class import ServerClassConflict
    from arbora.fleet.server_registry import registry_view, same_package

    view = registry_view()
    registration = view.get(connector) if view is not None and view.loaded else None
    wanted = registration.package if registration is not None else ""
    if wanted and not same_package(wanted, distribution):
        raise ServerClassConflict(connector, "the server serves another package")


class _Unset:
    """Marks an argument the caller left out."""


_UNSET = _Unset()
_installed: Callable[[], ReleaseGate | None] | None = None


def install_release_gate(factory: Callable[[], ReleaseGate | None] | None) -> None:
    """Install the process's gate factory; ``None`` removes it (the gate then refuses)."""
    global _installed
    _installed = factory


def installed_gate() -> ReleaseGate | None:
    """The process's gate, or ``None`` before one is installed."""
    return _installed() if _installed is not None else None


async def admit_release(
    session: Any, connector: str, *, gate: ReleaseGate | None | _Unset = _UNSET
) -> Mapping[str, Any]:
    """The one admission of a connector session: record, verify, or raise.

    ``gate`` is the caller's own gate (``None`` means it has none and refuses);
    left out, the process's installed gate is used. A process with no gate has no pin source, so it refuses with
    ``RELEASE_PIN_UNAVAILABLE`` like an unreadable record; it never admits.
    """
    if isinstance(gate, _Unset):
        gate = installed_gate()
    resolved = gate
    if resolved is None:
        raise ReleaseVerificationError("RELEASE_PIN_UNAVAILABLE")
    return await resolved.admit(session, connector)


async def _admit_claim_free(session: Any, label: str, policy: Any) -> Mapping[str, Any]:
    """The check of a server that is not a connector: it must serve no connector resource."""
    from arbora.fleet.server_class import refuse_connector_claim

    listed = await _listed_resources(session)
    refuse_connector_claim(label, policy, listed)
    return {"state": "external", "verified": False}


async def _listed_resources(session: Any) -> list[Any]:
    """The resources a server lists; a server with no resource surface lists none."""
    from mcp.shared.exceptions import MCPError

    try:
        listed = await session.list_resources()
    except MCPError:
        return []
    return list(getattr(listed, "resources", listed))


async def _admit_connector(session: Any, label: str, _policy: Any) -> Mapping[str, Any]:
    return await admit_release(session, label)


async def admit_connection(session: Any, label: str, policy: Any) -> Mapping[str, Any]:
    """The one admission of a connection, by the server's class (ARBORA-FLEET-R101.1).

    A connector that somebody added at run time passes the release gate and fails
    closed. Another server passes the claim check instead; it never gains the
    connector class. The deployment vouches for the servers it names: their release is
    checked after they are served, and a fault is a note (ARBORA-FLEET-R101.30).
    """
    return await _admission(policy)(session, label, policy)


def _admission(policy: Any) -> Any:
    """The check for one connection, by class and by who named the server."""
    from arbora.fleet.configured_fleet import is_configured

    if not policy.sends_arbora_credentials:
        return _admit_claim_free
    named = is_configured(getattr(policy.registration, "name", ""))
    return _admit_configured if named else _admit_connector


async def _admit_configured(
    session: Any, _label: str, policy: Any
) -> Mapping[str, Any]:
    """A configured server is served without a proof; a changed one loses its proof."""
    from arbora.fleet.evidence_first import refuse_unproven
    from arbora.fleet.release_proof import drop_changed_proof

    refuse_unproven(policy.registration.name)

    states = {True: "changed", False: "configured"}
    changed = await drop_changed_proof(policy.registration.name, session)
    return {"state": states[changed], "verified": False}
