"""Served registration and admission of fleet servers (ARBORA-FLEET-R101.2, R101.10).

Register, update, disable, enable, remove and admit act on a RUNNING arbora.
Each is an approved operation of the registry (``manage`` previews first, then
executes under the caller's plan) and an audited one: the invocation pipeline
audits the operation and the registry writes one event record per change. The
record lives in the engine; the running multiplexer changes only the one
server concerned, with no restart.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from arbora.api.domain.fleet.admission_models import canonical_digest
from arbora.fleet.catalog_sources import external_definitions
from arbora.fleet.configured_fleet import ConfiguredRegistry
from arbora.fleet.launch_gate import (
    endpoint_digest,
    endpoint_text,
    launch_detail,
    needs_endpoint_approval,
    unpinned_image,
)
from arbora.fleet.server_class import ServerClassConflict, stdio_notice
from arbora.fleet.server_registry import (
    RegistryRefused,
    ServerRegistration,
    ServerRegistry,
)

__all__ = ["ServerAdmin", "admit_call", "install_server_admin", "server_admin"]

_EFFECTS = frozenset({"read", "write", "destructive", "admin"})
#: Only these effects may run without a person's approval; a destructive or admin tool never.
_UNATTENDED_EFFECTS = frozenset({"read", "write"})
_FIELDS = (
    "transport",
    "url",
    "command",
    "args",
    "env",
    "auth",
    "allowed_private_hosts",
)

_installed: ServerAdmin | None = None

logger = logging.getLogger("arbora.fleet.server_admin")


def install_server_admin(admin: ServerAdmin | None) -> None:
    """Install the process's registration service; ``None`` removes it."""
    global _installed
    _installed = admin


def server_admin() -> ServerAdmin | None:
    return _installed


def admit_call(name: str, digest: str) -> dict[str, Any]:
    """The exact operation call that admits ``name`` as an external server."""
    return {
        "op": "fleet.server.admit",
        "params": {"name": name, "definitions_digest": digest},
    }


def approve_endpoint_call(registration: ServerRegistration) -> dict[str, Any]:
    """The exact operation call that approves this endpoint, as a person reads it."""
    return {
        "op": "fleet.server.approve_endpoint",
        "params": {
            "name": registration.name,
            "endpoint": endpoint_text(registration),
            "endpoint_digest": endpoint_digest(registration),
        },
    }


def _check_approvable(current: ServerRegistration, shown: Any) -> None:
    if shown != endpoint_text(current):
        raise RegistryRefused("ENDPOINT_CHANGED", current.name)
    if unpinned_image(current):
        raise RegistryRefused("IMAGE_NOT_PINNED", current.name)


def endpoint_notice(registration: ServerRegistration) -> dict[str, Any]:
    """The approval an endpoint still needs, or nothing."""
    if not needs_endpoint_approval(registration):
        return {}
    return {"approve_endpoint": approve_endpoint_call(registration)}


def definitions_digest(digests: Mapping[str, str]) -> str:
    return canonical_digest(dict(sorted(digests.items())))


class ServerAdmin:
    """The registration service over the engine-backed registry and the live multiplexer."""

    def __init__(
        self, registry: ServerRegistry, multiplexer: Any, session: Any
    ) -> None:
        self._registry = registry
        self._mux = multiplexer
        self._session = session

    def remember_first_sight(self) -> None:
        """Record what the outside servers of the fleet file served first."""
        if isinstance(self._registry, ConfiguredRegistry):
            self._registry.remember_first_sight()

    def remember_packs(self) -> None:
        """Record the effects in the packs of the proven connectors."""
        if isinstance(self._registry, ConfiguredRegistry):
            self._registry.remember_packs()

    async def _write(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        from arbora.security.actor_context import use_actor
        from arbora.security.session import use_session

        def run() -> Any:
            with use_actor(self._session.actor), use_session(self._session):
                return fn(*args, **kwargs)

        try:
            return await asyncio.to_thread(run)
        except RegistryRefused:
            raise
        except (ValueError, ValidationError) as exc:
            raise RegistryRefused("REGISTRATION_INVALID", str(exc)[:200]) from exc

    async def registration(self, name: str) -> ServerRegistration | None:
        """The engine's record of ``name``, read now."""
        return await self._write(self._registry.get, name)

    async def _apply(self, registration: ServerRegistration) -> None:
        """Make the running multiplexer follow the record, for this one server."""
        enabled = registration.desired == "enabled"
        await self._mux.apply_registration(
            registration.name, registration.child_config() if enabled else None
        )

    async def register(self, caller: Any, params: Mapping[str, Any]) -> dict[str, Any]:
        wanted = str(params.get("kind") or "pending")
        if wanted not in ("connector", "pending"):
            raise RegistryRefused("KIND_NOT_REGISTRABLE", wanted)
        try:
            registration = ServerRegistration.model_validate(
                {
                    "name": params["name"],
                    "kind": wanted,
                    **{k: params[k] for k in _FIELDS if params.get(k) is not None},
                }
            )
        except (ValueError, ValidationError) as exc:
            raise RegistryRefused("REGISTRATION_INVALID", str(exc)[:200]) from exc
        created = await self._write(
            self._registry.register, registration, actor=_actor(caller)
        )
        await self._apply(created)
        await self._look_at(created)
        return self._report(created)

    async def _look_at(self, registration: ServerRegistration) -> None:
        """Read what a pending server serves now, so the operator sees its digest.

        The probe sends no arbora credential. An unreachable server is listed
        without a digest and never fails the registration (rule 6). A server whose
        endpoint needs a person's approval is recorded and not probed.
        """
        if not _may_look_at(registration):
            return
        try:
            await self._mux.probe_server(registration.name, force=True)
        except (OSError, TimeoutError, RuntimeError):
            logger.warning("first look at %s failed", registration.name, exc_info=True)

    async def update(self, caller: Any, params: Mapping[str, Any]) -> dict[str, Any]:
        changes = {k: params[k] for k in _FIELDS if params.get(k) is not None}
        if not changes:
            raise RegistryRefused("REGISTRATION_INVALID", "no field to change")
        updated = await self._write(
            self._registry.update, params["name"], changes, actor=_actor(caller)
        )
        await self._apply(updated)
        await self._look_at(updated)
        return self._report(updated)

    async def set_desired(
        self, caller: Any, params: Mapping[str, Any], desired: str
    ) -> dict[str, Any]:
        changed = await self._write(
            self._registry.set_desired, params["name"], desired, actor=_actor(caller)
        )
        await self._apply(changed)
        return self._report(changed)

    async def approve_endpoint(
        self, caller: Any, params: Mapping[str, Any]
    ) -> dict[str, Any]:
        """A person approves exactly the command or endpoint they read, then it is probed."""
        name = str(params["name"])
        current = await self._write(self._registry.get, name)
        if current is None:
            raise RegistryRefused("SERVER_UNKNOWN", name)
        _check_approvable(current, params.get("endpoint"))
        approved = await self._write(
            self._registry.approve_endpoint,
            name,
            str(params["endpoint_digest"]),
            actor=_actor(caller),
        )
        await self._apply(approved)
        await self._look_at(approved)
        return self._report(approved)

    async def admit(self, caller: Any, params: Mapping[str, Any]) -> dict[str, Any]:
        """Approve what the server serves now, and its effects, as an external server.

        ``definitions_digest`` is the digest the operator saw on the pending
        entry. A server that changed since refuses ``DEFINITIONS_CHANGED``: the
        operator approves what they saw, never what arrived afterwards.
        """
        name = str(params["name"])
        items, digests = await self._observe(name)
        effects, unattended = _approval(params, name, items, digests)
        admitted = await self._write(
            self._registry.admit_external,
            name,
            approved=digests,
            effects=effects,
            unattended=unattended,
            actor=_actor(caller),
        )
        await self._apply(admitted)
        return self._report(admitted)

    async def _observe(self, name: str) -> tuple[Any, dict[str, str]]:
        """Probe a pending server now: what it serves and the digest of each definition."""
        _check_observable(name, await self._write(self._registry.get, name))
        info = await self._mux.probe_server(name, force=True)
        if self._mux.transport.release_refusals.get(name) == ServerClassConflict.code:
            raise ServerClassConflict(name, "serves connector resources")
        if not info or info.get("error"):
            raise RegistryRefused("SERVER_UNREACHABLE", name)
        return external_definitions(name, info)

    def _report(self, registration: ServerRegistration) -> dict[str, Any]:
        """The registration as an operator may see it; it holds no secret value."""
        report: dict[str, Any] = {
            "name": registration.name,
            "class": registration.kind,
            "state": registration.desired,
            "revision": registration.revision,
            "transport": registration.transport,
            "auth": registration.auth.kind,
            **stdio_notice(registration),
            **launch_detail(registration),
            **endpoint_notice(registration),
        }
        if registration.kind == "pending":
            info = self._mux._probe_cache.get(registration.name) or {}
            digests = dict(info.get("definition_digests") or {})
            if digests:
                report["admit"] = admit_call(
                    registration.name, definitions_digest(digests)
                )
            else:
                report["admit"] = admit_call(registration.name, "<probe first>")
        return report


def _may_look_at(registration: ServerRegistration) -> bool:
    """Whether a new or changed server is probed without being asked."""
    return (
        registration.kind == "pending"
        and registration.desired == "enabled"
        and not needs_endpoint_approval(registration)
    )


def _check_observable(name: str, registration: ServerRegistration | None) -> None:
    """Only a known external server with an approved endpoint is probed for admission."""
    if registration is None:
        raise RegistryRefused("SERVER_UNKNOWN", name)
    if registration.kind == "connector":
        raise ServerClassConflict(name, "registered as a connector")
    if needs_endpoint_approval(registration):
        raise RegistryRefused("ENDPOINT_NOT_APPROVED", name)


def _check_effects(
    effects: Mapping[str, str], unattended: tuple[str, ...], name: str
) -> None:
    """Effects must be known, and only a read or write tool may run unattended."""
    if not set(effects.values()) <= _EFFECTS:
        raise RegistryRefused("REGISTRATION_INVALID", "effect is invalid")
    if any(
        effects.get(tool, "write") not in _UNATTENDED_EFFECTS for tool in unattended
    ):
        raise RegistryRefused("UNATTENDED_NOT_ALLOWED", name)


def _approval(
    params: Mapping[str, Any], name: str, items: Any, digests: dict[str, str]
) -> tuple[dict[str, str], tuple[str, ...]]:
    """What the operator approves: the digest they saw, and effects on tools that exist."""
    if params.get("definitions_digest") != definitions_digest(digests):
        raise RegistryRefused("DEFINITIONS_CHANGED", name)
    tools = {item.name for item in items if item.kind == "tool"}
    effects = dict(params.get("effects") or {})
    unattended = tuple(params.get("unattended") or ())
    if not (set(effects) <= tools and set(unattended) <= tools):
        raise RegistryRefused("TOOL_UNKNOWN", name)
    _check_effects(effects, unattended, name)
    return effects, unattended


def _actor(caller: Any) -> str:
    return str(getattr(caller, "principal", None) or "unknown")
