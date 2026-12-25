"""The host-composed identity services: SCIM routes and the directory sync job.

``ARBORA-IDENTITY-R011.2.4`` (SCIM routes) and ``ARBORA-IDENTITY-R010.2.3.2`` (scheduled
directory sync) are built as ports; this module is their production caller. The composition
root gives it the engine administration port and a service-scoped runtime, and it answers the
objects the served host mounts and starts. Arbora keeps no account store: every effect is one
engine ``Identity`` request made as the host service identity.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from arbora.identity.directory_sync import (
    JOB_ID,
    Directory,
    SyncConfig,
    SyncRefused,
    directory_sync_config,
    run_sync,
)
from arbora.identity.engine import IdentityUnavailable
from arbora.identity.engine_admin import IdentityRefused
from arbora.identity.ldap import LdapBindConfig
from arbora.identity.scim import ScimServiceCredential
from arbora.identity.scim_engine import EngineScimIdentity
from arbora.identity.scim_routes import ScimPorts

__all__ = [
    "SCIM_CREDENTIALS_PATH",
    "DirectorySyncService",
    "EngineScimIdentity",
    "ServiceIdentityPort",
    "directory_sync_service",
    "scim_ports_from_store",
]

#: The secret-backend path of the SCIM service credentials: a JSON object of provider id to
#: bearer token. Each provider has its own token (ARBORA-IDENTITY-R011.1).
SCIM_CREDENTIALS_PATH = "arbora/identity/scim-credentials"
_ADMINISTRATION = "identity:admin"
#: The engine calls of SCIM, and no other. It gives nobody a role and reads no list of people.
SCIM_CALLS = frozenset(
    {
        ("idp", "link"),
        ("idp", "list"),
        ("idp", "resolve_link"),
        ("session", "revoke_all"),
        ("user", "create"),
        ("user", "get"),
        ("user", "set_status"),
    }
)
#: The engine calls of the directory sync, and no other. It makes no account.
SYNC_CALLS = frozenset(
    {
        ("access", "change_user_role"),
        ("access", "list_roles"),
        ("session", "revoke_all"),
        ("user", "list"),
        ("user", "set_status"),
    }
)
_CREATED_WITH = frozenset({"principal_id", "username", "roles", "kind"})
_log = logging.getLogger("arbora.audit.identity")


def _emit(event: Mapping[str, str]) -> None:
    _log.info("identity.service", extra={"audit": dict(event)})


class ServiceIdentityPort:
    """``IdentityAdminPort.identity`` as the host service identity of one tenant.

    The runtime mints exactly ``scopes`` for the tenant, so the port takes no client or
    claims from a caller. The scopes are some that the process holds.
    """

    def __init__(
        self,
        admin: Any,
        runtime: Any,
        service_claims: Callable[[str, frozenset[str]], Awaitable[Mapping[str, Any]]],
        tenant: Callable[[], str],
        scopes: frozenset[str],
    ) -> None:
        self._scopes = scopes
        self._admin = admin
        self._runtime = runtime
        self._claims = service_claims
        self._tenant = tenant

    async def identity(
        self,
        client: Any,
        claims: Mapping[str, Any],
        family: str,
        op: str,
        request: Mapping[str, Any] | None = None,
        *,
        expect: str,
    ) -> Any:
        tenant = self._tenant()
        async with self._runtime.as_service(
            tenant, required_scopes=self._scopes
        ) as service_client:
            service_claims = await self._claims(tenant, self._scopes)
            return await self._admin.identity(
                service_client, service_claims, family, op, request, expect=expect
            )

    async def reached(self, principal: str) -> set[str]:
        """The roles that count for an active person now."""
        return set(await self._admin.reached(principal))


def _is_plain_person(request: Mapping[str, Any]) -> bool:
    """Whether a creation makes a person without any right."""
    plain = request.get("kind") == "human" and request.get("roles") == []
    return plain and request.keys() <= _CREATED_WITH


class ProvisioningPort:
    """The administration port of SCIM and the directory sync (ARBORA-IDENTITY-R060).

    The process does not hold the right to administer people. Each call here makes itself a
    credential with that one right, for one of its ``calls``, and forgets it with the call.
    The two users have a port each, with the calls that they need. Only the host hands it over: no binding, operation or
    connector can reach it, and inside an agent run it refuses.
    """

    def __init__(
        self,
        admin: Any,
        connect: Callable[[], Awaitable[Any]],
        process: Callable[[], Mapping[str, Any]],
        calls: frozenset[tuple[str, str]],
        *,
        emit: Callable[[Mapping[str, str]], None] = _emit,
    ) -> None:
        self._calls = calls
        self._admin = admin
        self._connect = connect
        self._process = process
        self._emit = emit

    async def identity(
        self,
        client: Any,
        claims: Mapping[str, Any],
        family: str,
        op: str,
        request: Mapping[str, Any] | None = None,
        *,
        expect: str,
    ) -> Any:
        """One call as the process with one right; ``client`` and ``claims`` are not used."""
        with self._noted(f"{family}.{op}"):
            self._require_own(family, op, request)
            own = {**self._process(), "roles": [], "delegation": []}
            own["scopes"] = [_ADMINISTRATION]
            return await self._admin.identity(
                await self._connect(), own, family, op, request, expect=expect
            )

    def _require_own(self, family: str, op: str, request: Any) -> None:
        from arbora.run_origin import in_agent_run

        known = (family, op) in self._calls and not in_agent_run()
        if not known or (op == "create" and not _is_plain_person(request or {})):
            raise PermissionError("this call is not one of the provisioning of people")

    @contextmanager
    def _noted(self, call: str) -> Iterator[None]:
        """Write down the call and how it ended; the evidence names no person."""
        outcome = "done"
        try:
            yield
        except BaseException as error:
            outcome = str(getattr(error, "code", type(error).__name__))
            raise
        finally:
            self._emit({"op": "provisioning", "call": call, "outcome": outcome})

    async def reached(self, principal: str) -> set[str]:
        """The roles that count for an active person now."""
        return set(await self._admin.reached(principal))


def _delivered_credentials(raw: Any) -> dict[str, ScimServiceCredential]:
    """Bearer token to provider-bound credential from the delivered JSON, else empty."""
    try:
        providers = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    if not isinstance(providers, dict):
        return {}
    return {
        token: ScimServiceCredential(provider_id=provider, token_id=provider)
        for provider, token in providers.items()
        if isinstance(provider, str) and isinstance(token, str) and provider and token
    }


def scim_ports_from_store(
    store: Any,
    port: Any,
    people: Any,
    *,
    emit: Callable[[Mapping[str, str]], None] = _emit,
) -> ScimPorts | None:
    """The SCIM ports of the host, or ``None`` when no credential is delivered.

    ``store.get`` reads the credential object; an absent or malformed value mounts nothing,
    so the route answers 404 rather than an open endpoint.
    """
    credentials = _delivered_credentials(store.get(SCIM_CREDENTIALS_PATH))
    if not credentials:
        return None
    return ScimPorts(
        credentials=credentials,
        identity=lambda provider: EngineScimIdentity(port, people, provider),
        emit=emit,
    )


_NOT_APPLIED = (
    SyncRefused,
    IdentityRefused,
    IdentityUnavailable,
    OSError,
    RuntimeError,
)


class DirectorySyncService:
    """The ``identity.directory_sync`` scheduler job (ARBORA-IDENTITY-R010.2.3.2).

    A background service: one :func:`run_sync` every ``interval_seconds`` of the injected
    clock. A refused run (bind failure, deprovision fraction) skips and keeps the prior
    state; the next tick tries again.
    """

    job_id = JOB_ID

    def __init__(
        self,
        port: Any,
        directory: Directory,
        config: SyncConfig,
        clock: Any,
        *,
        emit: Callable[[Mapping[str, str]], None] = _emit,
    ) -> None:
        self._port = port
        self._directory = directory
        self._config = config
        self._clock = clock
        self._emit = emit

    async def tick(self) -> bool:
        """One run; ``True`` when it applied, ``False`` when it was refused."""
        try:
            await run_sync(
                self._port,
                None,
                {},
                self._directory,
                self._config,
                emit=self._emit,
            )
        except _NOT_APPLIED as error:
            # The next run tries again; an ended job would leave people their rights.
            _log.warning("a directory sync did not apply: %s", type(error).__name__)
            return False
        return True

    async def run(self, should_stop: Callable[[], bool]) -> None:
        while not should_stop():
            await self.tick()
            await self._clock.sleep(self._config.interval_seconds)


def _is_on(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def directory_sync_service(
    read: Callable[..., Any],
    port: Any,
    clock: Any,
    directory_factory: Callable[[], Directory],
    *,
    emit: Callable[[Mapping[str, str]], None] = _emit,
) -> DirectorySyncService | None:
    """The job when the deployment configures LDAPS, else ``None``.

    ``read(name, default)`` is the deployment settings reader. The group-to-role mapping is a
    JSON object of group DN to role names.
    """
    host = str(read("ARBORA_LDAP_HOST", "") or "").strip()
    if not host:
        return None
    mapping = json.loads(str(read("ARBORA_LDAP_GROUP_ROLES", "{}") or "{}"))
    bind = LdapBindConfig(
        host=host,
        port=int(str(read("ARBORA_LDAP_PORT", "636") or "636")),
        bind_dn=str(read("ARBORA_LDAP_BIND_DN", "") or ""),
    )
    block = {
        "sync_interval_seconds": int(
            str(read("ARBORA_LDAP_SYNC_INTERVAL_S", "900") or "900")
        ),
        "max_deprovision_fraction": float(
            str(read("ARBORA_LDAP_MAX_DEPROVISION_FRACTION", "0.2") or "0.2")
        ),
        "same_names": _is_on(read("ARBORA_LDAP_SAME_NAMES_AS_PROVIDER", "")),
    }
    config = directory_sync_config({"identity": {"ldap": block}}, bind, mapping)
    return DirectorySyncService(port, directory_factory(), config, clock, emit=emit)
