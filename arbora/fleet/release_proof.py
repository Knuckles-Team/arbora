"""Prove the release of a served connector without holding it up (ARBORA-FLEET-R101.27).

The handshake reads the release evidence next to the tool list. The evidence is checked
against the recorded release after the connector is served. Until that succeeds the
connector's own statements about its tools count for nothing: they are undeclared, so
each call asks a person. A proof is held for one name, one address and one evidence; any
other value of the three is unproven again.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.configured_fleet import ConfiguredView, is_configured
from arbora.fleet.release_gate import RELEASE_URI, ReleaseGate, release_view
from arbora.fleet.server_class import ServerClass, policy_for
from arbora.fleet.server_registry import registry_view

__all__ = [
    "EVIDENCE",
    "drop_changed_proof",
    "is_proven",
    "keep_proof",
    "prove",
    "proven_evidence",
    "read_evidence",
    "undeclared",
]

logger = logging.getLogger(__name__)

#: The key of a probe that holds the release evidence the server gave with it.
EVIDENCE = "release_evidence"
#: The fields of a listed definition in which a server describes itself.
_CLAIMS = frozenset({"_meta", "meta"})


class _Kept:
    """The release evidence read with the handshake, as the view the gate reads."""

    def __init__(self, evidence: str) -> None:
        self._evidence = evidence

    async def list_resources(self) -> list[Any]:
        return [SimpleNamespace(uri=RELEASE_URI)] if self._evidence else []

    async def read_resource(self, _uri: str) -> str:
        return self._evidence


async def read_evidence(server: str, session: Any) -> str:
    """The release evidence a connector serves; empty when it serves none."""
    if policy_for(server).server_class is not ServerClass.CONNECTOR:
        return ""
    try:
        return await release_view(session).read_resource(RELEASE_URI)
    except Exception:  # an optional resource: without it the connector is unproven
        logger.debug("%s serves no release evidence", server, exc_info=True)
        return ""


def _configured_view() -> ConfiguredView | None:
    view = registry_view()
    return view if isinstance(view, ConfiguredView) else None


def is_proven(server: str, info: Mapping[str, Any]) -> bool:
    """Whether the evidence of this probe was proven for this name at this address.

    A server that somebody added at run time passed the gate before its first answer.
    """
    view = _configured_view()
    if view is None or not is_configured(server):
        return True
    evidence = str(info.get(EVIDENCE) or "")
    return bool(evidence) and view.proven_evidence(server) == evidence


def proven_evidence(server: str) -> str:
    """The evidence whose proof arbora holds for this server; empty without one."""
    view = _configured_view()
    return view.proven_evidence(server) if view is not None else ""


async def prove(gate: ReleaseGate, server: str, evidence: str) -> Mapping[str, Any]:
    """Check the evidence and keep the proof, or raise ``ReleaseVerificationError``."""
    view = _configured_view()
    registration = view.get(server) if view is not None else None
    report = await gate.prove(_Kept(evidence), server)
    if view is not None and registration is not None:
        view.keep_proof(registration, evidence)
    return report


def keep_proof(server: str, evidence: str) -> None:
    """Keep the proof of a release that an onboarding pass has verified."""
    view = _configured_view()
    registration = view.get(server) if view is not None else None
    if view is not None and registration is not None and evidence:
        view.keep_proof(registration, evidence)


async def drop_changed_proof(server: str, session: Any) -> bool:
    """Drop the proof of a server that now serves another release; whether it did."""
    view = _configured_view()
    known = view.proven_evidence(server) if view is not None else ""
    if view is None or not known or await read_evidence(server, session) == known:
        return False
    logger.warning("%s serves another release than the proven one", server)
    view.drop_proof(server)
    return True


def undeclared(item: CatalogItem) -> CatalogItem:
    """The item of an unproven connector: nothing it says about itself lowers a check.

    Every call of a tool asks a person, no service identity is used, and the scopes the
    last proven pack asked for stay.
    """
    details = {k: v for k, v in (item.details or {}).items() if k not in _CLAIMS}
    tool = item.kind == "tool"
    stays_admin = item.effect_override == "admin"
    if tool:
        details["attended_only"] = True
    return replace(
        item,
        annotations=None,
        effect_override=("admin" if stays_admin else "destructive") if tool else None,
        credential_mode="delegated",
        executor_scopes=frozenset(),
        subject_id=None,
        details={**details, "release": "unproven"},
    )
