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
import contextvars
import logging
import threading
from collections.abc import Coroutine, Mapping
from typing import Any, NoReturn, cast

from pydantic import ValidationError

from arbora.api.domain.fleet.admission_models import canonical_digest
from arbora.fleet.admitted_lists import confirmed_definitions, has_no_list_for_all
from arbora.fleet.catalog_sources import external_definitions
from arbora.fleet.configured_fleet import ConfiguredRegistry, ConfiguredView
from arbora.fleet.declared_addresses import undeclared_inputs
from arbora.fleet.launch_gate import (
    endpoint_digest,
    endpoint_text,
    launch_detail,
    needs_endpoint_approval,
    only_the_file_counts,
    unpinned_image,
)
from arbora.fleet.release_proof import (
    EFFECT_ORDER,
    awaits_confirmation,
    declared_effects,
)
from arbora.fleet.server_class import ServerClassConflict, stdio_notice
from arbora.fleet.server_registry import (
    RegistryRefused,
    ServerRegistration,
    ServerRegistry,
    registry_view,
)
from arbora.fleet.shared_multiplexer import apply_where_served, run_where_served
from arbora.fleet.whose_system import whose_system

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

#: How long arbora waits before it tries again to record how a check ended.
PROOF_RETRY_S = 60.0

_installed: ServerAdmin | None = None

logger = logging.getLogger("arbora.fleet.server_admin")


def install_server_admin(admin: ServerAdmin | None) -> None:
    """Install the process's registration service; ``None`` removes it."""
    global _installed
    _installed = admin


def server_admin() -> ServerAdmin | None:
    return _installed


def admit_call(name: str, digest: str, **stated: Any) -> dict[str, Any]:
    """The exact operation call that admits ``name``; ``effects`` for a connector."""
    params = {"name": name, "definitions_digest": digest, **stated}
    return {"op": "fleet.server.admit", "params": params}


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
    _check_counts(current)


def _check_counts(current: ServerRegistration) -> None:
    if only_the_file_counts(current):
        raise RegistryRefused("COMMAND_NOT_APPROVED", "name it in the fleet file")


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
        #: The steps of :meth:`follow` that still run.
        self._following: set[asyncio.Task[None]] = set()
        #: Waits to record the outcomes that the engine did not take.
        self._late: threading.Timer | None = None

    def remember_first_sight(self) -> None:
        """Record what the fleet file names, and what its outside servers served first."""
        if isinstance(self._registry, ConfiguredRegistry):
            self._registry.remember_settings()
            self._registry.remember_first_sight()

    def remember_packs(self) -> None:
        """Record the effects in the packs of the proven connectors."""
        if isinstance(self._registry, ConfiguredRegistry):
            self._registry.remember_packs()
            self._registry.remember_proofs()

    async def record_proof(self, name: str) -> None:
        """Record how the check of a connector's release ended, for every process."""
        if isinstance(self._registry, ConfiguredRegistry):
            await self._write(self._registry.remember_proof, name)
            self._write_late(self._registry)

    def _write_late(self, registry: ConfiguredRegistry) -> None:
        """Try again after a minute until every outcome is recorded.

        Until then only this process refuses a connector whose proof failed. The timer is
        a thread, because the loop of the caller may end before.
        """
        waits = self._late is not None and self._late.is_alive()
        if waits or not registry.unwritten():
            return

        def again() -> None:
            self._late = None
            self._as_process(registry.remember_proofs)
            self._write_late(registry)

        self._late = threading.Timer(PROOF_RETRY_S, again)
        self._late.daemon = True
        self._late.start()

    def follow(self, name: str) -> None:
        """Have the running multiplexer take over a switch that another process set.

        The request that notices it only starts the step. The step runs under arbora's own
        identity and sees nothing of that request: its handshake serves everybody.
        """
        self._go_on(self._follow_as_process(name))

    def _go_on(self, step: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.get_running_loop().create_task(
            step, context=contextvars.Context()
        )
        self._following.add(task)
        task.add_done_callback(self._following.discard)
        return task

    async def _follow_as_process(self, name: str) -> None:
        from arbora.security.actor_context import use_actor
        from arbora.security.session import use_session

        with use_actor(self._session.actor), use_session(self._session):
            await self._follow(name)

    async def _follow(self, name: str) -> None:
        view = registry_view()
        found = view.get(name) if view is not None else None
        try:
            if found is None or not found.wanted:
                await apply_where_served(self._mux, name, None)
            else:
                await self._serve_again(found)
        except Exception:  # each call still asks the engine
            logger.warning("the catalog does not follow %s", name, exc_info=True)

    async def _serve_again(self, registration: ServerRegistration) -> None:
        """Serve it with a new handshake and a new check of its release."""
        from arbora.fleet.fleet_start import settle_server

        await self._apply(registration)
        await self._mux.probe_server(registration.name, force=True)
        await settle_server(self._mux, registration.name)

    def _as_process(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        """Run it under arbora's own identity."""
        from arbora.security.actor_context import use_actor
        from arbora.security.session import use_session

        with use_actor(self._session.actor), use_session(self._session):
            return fn(*args, **kwargs)

    async def _write(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return await asyncio.to_thread(self._as_process, fn, *args, **kwargs)
        except RegistryRefused:
            raise
        except (ValueError, ValidationError) as exc:
            raise RegistryRefused("REGISTRATION_INVALID", str(exc)[:200]) from exc

    async def registration(self, name: str) -> ServerRegistration | None:
        """The engine's record of ``name``, read now."""
        return await self._write(self._registry.get, name)

    async def _apply(self, registration: ServerRegistration) -> None:
        """Make the running multiplexer follow the record, for this one server."""
        enabled = registration.wanted
        await apply_where_served(
            self._mux,
            registration.name,
            registration.child_config() if enabled else None,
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
        _require_login_of_the_file(registration)
        created = await self._write(
            self._registry.register, registration, actor=_actor(caller)
        )
        await self._apply(created)
        await self._look_at(created)
        return self._report(created) | _only_after_a_sign_in(created)

    async def _look_at(self, registration: ServerRegistration) -> None:
        """Read what a pending server serves now, so the operator sees its digest.

        The probe sends no arbora credential. An unreachable server is listed
        without a digest and never fails the registration (rule 6). A connector is read
        in the background instead, with its pack. A server whose endpoint needs a
        person's approval is recorded and not probed.
        """
        _read_soon(registration)
        if not _may_be_looked_at(registration):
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
        return self._report(updated) | _only_after_a_sign_in(updated)

    async def set_desired(
        self, caller: Any, params: Mapping[str, Any], desired: str
    ) -> dict[str, Any]:
        changed = await self._write(
            self._registry.set_desired, params["name"], desired, actor=_actor(caller)
        )
        await self._switch(changed)
        return self._report(changed)

    async def _switch(self, registration: ServerRegistration) -> None:
        """Try a failed server again, or connect or leave the server as recorded."""
        if not await self._tried_again(registration):
            await self._apply(registration)
        _read_soon(registration)

    def try_again(self, name: str) -> asyncio.Task[None]:
        """Try a failed server again here, because a person did so in another process.

        Who needs to know that the new try has begun waits for the task.
        """
        return self._go_on(self._try_named(name))

    async def _try_named(self, name: str) -> None:
        view = registry_view()
        found = view.get(name) if view is not None else None
        try:
            if found is not None:
                await self._tried_again(found)
        except Exception:  # the next look at the server tries it again
            logger.warning("%s is not tried again", name, exc_info=True)

    async def _tried_again(self, registration: ServerRegistration) -> bool:
        """Whether this server had failed and now gets one more restart budget.

        The connection belongs to arbora: it takes nothing of the request that asked. Its
        new life begins on the loop that serves, never on the one that asked for it.
        """

        async def on_its_loop() -> bool:
            return self._retried(registration)

        return await run_where_served(on_its_loop)

    def _retried(self, registration: ServerRegistration) -> bool:
        runtime = self._mux.children.get(registration.name)
        if runtime is None or not registration.wanted:
            return False
        context = contextvars.Context()
        return bool(context.run(self._as_process, runtime.retry))

    async def set_readers(
        self,
        caller: Any,
        name: str,
        readers: tuple[str, ...],
        *,
        revision: int,
        writers: tuple[str, ...] | None = None,
    ) -> tuple[str, ...]:
        """Record who reads and who writes there; the running server stays as it is."""
        changed = await self._write(
            self._registry.set_readers,
            name,
            readers,
            revision=revision,
            writers=writers,
            actor=_actor(caller),
        )
        return changed.readers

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
        return self._report(approved) | _only_after_a_sign_in(approved)

    async def set_system(
        self, caller: Any, params: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Record whose system this server works at; the running server stays as it is."""
        name, wanted = str(params["name"]), str(params["system"])
        current = await self.registration(name)
        if current is None:
            raise RegistryRefused("SERVER_UNKNOWN", name)
        if whose_system(name).system != params["replaces"]:
            raise RegistryRefused("REGISTRATION_CONFLICT", "the mark changed")
        await self._write(
            self._registry.set_system,
            name,
            "" if wanted == "declared" else wanted,
            revision=current.revision,
            actor=_actor(caller),
        )
        return {"name": name, "system": whose_system(name).shown()}

    async def hold_by_call(self, name: str, reason: str) -> None:
        """Record that a connector broke the contract of ``effect_by_call``."""
        await self._write(self._registry.set_by_call_hold, name, reason, actor="arbora")

    async def recorded(self, name: str) -> ServerRegistration | None:
        """The record the engine holds now; every process sees the same one."""
        return await self._write(self._registry.recorded, name)

    async def release_hold(
        self, caller: Any, params: Mapping[str, Any]
    ) -> dict[str, Any]:
        """A person looked at the reason; the connector judges its calls again."""
        cleared = await self._write(
            self._registry.set_by_call_hold,
            params["name"],
            "",
            actor=_actor(caller),
        )
        return self._report(cleared)

    async def admit(self, caller: Any, params: Mapping[str, Any]) -> dict[str, Any]:
        """Approve what the server serves now, and its effects, as an external server.

        A configured connector without a proven pack stays a connector; its tools and
        their effects are confirmed (ARBORA-FLEET-R101.40).

        ``definitions_digest`` is the digest the operator saw on the pending
        entry. A server that changed since refuses ``DEFINITIONS_CHANGED``: the
        operator approves what they saw, never what arrived afterwards.
        """
        name = str(params["name"])
        info = await self._observe(name)
        items, digests = external_definitions(name, info)
        effects, unattended = _approval(params, name, items, digests)
        own = has_no_list_for_all(self._registry.get(name))
        asked = _asked_of_a_person(declared_effects(info), effects, own=own)
        _require_stated(name, effects, unattended, asked)
        kept = {False: _whole_list, True: _for_everybody}[own]
        decided = {"effects": effects, "actor": _actor(caller)}
        decided |= kept(name, info, digests, effects)
        done = await self._recorded(name, unattended, decided)
        return self._report(done)

    async def _recorded(
        self, name: str, unattended: tuple[str, ...], decided: Mapping[str, Any]
    ) -> ServerRegistration:
        """Write the decision; a connector runs on, an external server starts anew."""
        if awaits_confirmation(name):
            return await self._write(self._registry.confirm_connector, name, **decided)
        admitted = await self._write(
            self._registry.admit_external, name, unattended=unattended, **decided
        )
        await self._apply(admitted)
        return admitted

    async def _observe(self, name: str) -> Mapping[str, Any]:
        """Ask the server now, as the caller where it answers each person: what it serves."""
        current = await self._write(self._registry.get, name)
        if current is None:
            raise RegistryRefused("SERVER_UNKNOWN", name)
        _require_admissible(current)
        _require_approved_endpoint(current)
        info = await self._mux.probe_server(name, force=True)
        if self._mux.transport.release_refusals.get(name) == ServerClassConflict.code:
            raise ServerClassConflict(name, "serves connector resources")
        if not info or info.get("error"):
            _refuse_silent(current)
        return cast("Mapping[str, Any]", info)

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


def _read_soon(registration: ServerRegistration) -> None:
    """Have the pack of a connector imported now and not by the next pass (R041.2.1).

    Nobody waits for it: the onboarding tries again by itself, and its state is in the
    status of the connector.
    """
    view = registry_view()
    served = registration.kind == "connector" and registration.wanted
    if served and isinstance(view, ConfiguredView):
        view.read_soon(registration.name)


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


def _asked_of_a_person(
    stated: Mapping[str, str], effects: Mapping[str, str], *, own: bool
) -> Mapping[str, str]:
    """What the confirmation has to name: every tool, or those chosen of an own list."""
    return {tool: stated[tool] for tool in effects} if own else stated


def _whole_list(
    _name: str,
    _info: Mapping[str, Any],
    digests: Mapping[str, str],
    _effects: Mapping[str, str],
) -> dict[str, Any]:
    return {"approved": digests}


def _for_everybody(
    name: str,
    info: Mapping[str, Any],
    digests: Mapping[str, str],
    effects: Mapping[str, str],
) -> dict[str, Any]:
    """The tools that the administrator names, of a list that was made for them alone.

    Everything else in it stays with them, also its digest (ARBORA-IDENTITY-R059.8).
    """
    if not effects:
        raise RegistryRefused("REGISTRATION_INVALID", f"{name}: name each tool")
    return {
        "approved": {f"tool:{tool}": digests[f"tool:{tool}"] for tool in effects},
        "definitions": confirmed_definitions(info, effects.keys()),
    }


_FILE_ENTRY = (
    "its tools are listed only after a sign-in: name the server with its oauth_provider, "
    "or with the header it needs, under mcpServers in mcp_config.json; then connect an "
    "account and confirm the tools"
)


_SIGN_IN_FIRST = "SIGN_IN_BEFORE_ADMISSION"


def _may_be_looked_at(registration: ServerRegistration) -> bool:
    """An account is never shown to an address that nobody has approved."""
    return all(
        (
            registration.kind == "pending",
            registration.wanted,
            not _only_after_a_sign_in(registration),
            not needs_endpoint_approval(registration),
        )
    )


def _require_admissible(current: ServerRegistration) -> None:
    if current.kind == "connector":
        _require_awaited(current.name)
    elif _only_after_a_sign_in(current):
        raise RegistryRefused(_SIGN_IN_FIRST, _FILE_ENTRY)


def _require_approved_endpoint(current: ServerRegistration) -> None:
    if needs_endpoint_approval(current):
        raise RegistryRefused("ENDPOINT_NOT_APPROVED", current.name)


def _refuse_silent(current: ServerRegistration) -> NoReturn:
    if _only_after_a_sign_in(current):
        raise RegistryRefused(_SIGN_IN_FIRST, _FILE_ENTRY)
    raise RegistryRefused("SERVER_UNREACHABLE", current.name)


def _require_login_of_the_file(registration: ServerRegistration) -> None:
    """Only the fleet file gives a server a login provider (ARBORA-FLEET-R101.25)."""
    asks = registration.auth.kind == "oauth"
    if asks and undeclared_inputs(registration.child_config()):
        raise RegistryRefused(_SIGN_IN_FIRST, _FILE_ENTRY)


def _only_after_a_sign_in(registration: ServerRegistration) -> dict[str, str]:
    """Why a pending server has no tools to admit, and what brings it in.

    Pending means that nobody has decided to trust the address, so no person's account is
    used there (ARBORA-FLEET-R101.61).
    """
    view = registry_view()
    refused = view is not None and registration.name in view.asks_for_a_sign_in
    asks = refused or registration.auth.kind == "oauth"
    if registration.kind != "pending" or not asks:
        return {}
    return {"reason": "tools are listed only after a sign-in", "next_step": _FILE_ENTRY}


def _require_awaited(name: str) -> None:
    """Only a connector without a proven pack takes a person's word (R101.40)."""
    if not awaits_confirmation(name):
        raise ServerClassConflict(name, "registered as a connector")


def _require_stated(name: str, *confirmed: Any) -> None:
    """The rules for a connector; an outside server has those of its admission."""
    if awaits_confirmation(name):
        _require_whole_list(name, *confirmed)


def _require_whole_list(
    name: str,
    effects: Mapping[str, str],
    unattended: tuple[str, ...],
    stated: Mapping[str, str],
) -> None:
    """A person confirms every tool of a connector, and none milder than it says itself."""
    if unattended or effects.keys() != stated.keys():
        raise RegistryRefused("REGISTRATION_INVALID", "name each tool with its effect")
    order = EFFECT_ORDER.index
    if any(order(effects[tool]) < order(stated[tool]) for tool in stated):
        raise RegistryRefused("REGISTRATION_INVALID", "a tool states more than that")


def _actor(caller: Any) -> str:
    return str(getattr(caller, "principal", None) or "unknown")
