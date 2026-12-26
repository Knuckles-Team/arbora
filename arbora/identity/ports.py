"""Injected owner ports; these are not generated EG wire response schemas.

The public EG resolution currently lacks source expiry and browser session
facts. Composition must supply them from qualified authority or remain
unavailable. No port is selected from request headers or ASGI state.
"""

import contextlib
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from functools import lru_cache, partial
from typing import Any, Protocol

from arbora.observability.state import IdentityContract

from .engine import IdentityUnavailable, Resolution

#: Where the provider sends a person back who confirms something with a fresh sign-in.
#: An address of its own: the answer of an ordinary sign-in never comes here.
FRESH_CALLBACK = "/auth/fresh/callback"


def pkce_challenge(verifier: str) -> str:
    """The ``S256`` challenge of a PKCE verifier."""
    from .oidc_transport import pkce_challenge as challenge

    return challenge(verifier)


def native_signin_scopes() -> list[str]:
    """The sign-in scopes of the native MCP client (ARBORA-IDENTITY-R030.4.8).

    Served packages read the one declared client contract through this port,
    so the scopes that the protected-resource metadata advertises are never a
    second copy of the contract.
    """
    from .client_contract import NATIVE_DEFAULT_SCOPES

    return list(NATIVE_DEFAULT_SCOPES)


def identity_broker(config: Any, keys: Any, session: Callable[[], Any]) -> Any:
    """The host's one identity broker, or ``None`` without a credential (R026.9).

    Served packages build the broker through this port, never from the runtime module.
    """
    from .broker_credential import identity_broker as build

    return build(config, keys, session)


def bind_people(config: Any, broker: Any, **engine: Any) -> None:
    """Give the doors the directory that names people (ARBORA-IDENTITY-R009.3)."""
    from .people_directory import bind_people as bind

    bind(config, broker, **engine)


def web_page_origin(config: Any) -> str:
    """The address of arbora's page in the browser of a person; empty without one."""
    from .fresh_flow import page_origin

    return page_origin(config)


def plan_sign_in(config: Any, broker: Any, **engine: Any) -> Any:
    """The fresh sign-in with which a person confirms one held plan."""
    from .plan_sign_in import plan_sign_in as build

    return build(config, broker, **engine)


def web_page(config: Any) -> dict[str, Any]:
    """Where arbora's own page lives and the provider's client that people use there."""
    from .fresh_flow import page_origin
    from .web_client import web_client

    return {"console_origin": page_origin(config), "web_client": web_client()}


def check_sign_in_settings(config: Any) -> None:
    """Refuse the boot when the settings admit everybody or several providers."""
    from .sign_in_checks import check_sign_in_settings as check

    check(config)


async def check_registered_provider(
    config: Any, admin: Any, connect: Any, claims: Callable[[], Mapping[str, Any]]
) -> None:
    """Refuse the boot when the store was set up with another provider."""
    from .sign_in_checks import check_registered_provider as check

    if not config.auth_jwt_issuer:
        return

    async def providers() -> Any:
        return await admin.identity(
            await connect(), claims(), "idp", "list", expect="idps"
        )

    await check(providers, config)


async def check_identity_broker(broker: Any, *, external: bool = False) -> None:
    """Refuse the boot without the broker an external store needs, or with a bad one."""
    from .broker_credential import check_identity_broker as check

    await check(broker, external=external)


async def sign_in_readiness(broker: Any, config: Any = None) -> dict[str, Any]:
    """Who may enter, and the entry while nobody can sign in (R026.10, R009.3).

    Reported, never gating: calls with a token that arbora already accepts still work.
    """
    state = None if broker is None else await broker.sign_in_state()
    entry = {} if state is None else {"sign_in": state}
    return {**entry, **_provider_readiness(config)}


def _provider_readiness(config: Any) -> dict[str, Any]:
    """Who the provider lets in, and how far the setup has come; empty without one."""
    from .setup_record import read_state
    from .sign_in_checks import who_may_enter

    if config is None or not config.auth_jwt_issuer:
        return {}
    entry = {"who_may_enter": who_may_enter(config), "sign_in_setup": read_state()}
    return {name: value for name, value in entry.items() if value}


async def report_broker_entry(
    broker: Any, admin: Any, connect: Any, claims: Callable[[], Mapping[str, Any]]
) -> None:
    """Warn at the start when the engine's directory does not hold the broker (R013.8).

    ``connect`` gives the client of the process and ``claims`` its own verified claims.
    While the broker's issuer does not answer there is nothing to compare: arbora starts,
    and the readiness reports the sign-in as unavailable until the issuer is back.
    """
    from .broker_entry import report_missing_entry
    from .broker_token import BrokerUnavailable

    async def read(principal: str) -> Any:
        return await admin.identity(
            await connect(),
            claims(),
            "user",
            "get",
            {"id": principal},
            expect="user",
        )

    with contextlib.suppress(BrokerUnavailable):
        await report_missing_entry(read, str((await broker())["principal"]))


@dataclass(frozen=True, slots=True, repr=False)
class CredentialState:
    """Exact credential's current owner response, supplied by an injected port."""

    resolution: Resolution
    expires_at_ms: int
    #: The opaque session reference of ``MEDULLA-IDENTITY-R708`` for a session-backed
    #: credential (ARBORA-IDENTITY-R029.4); ``None`` for an API key or external identity.
    session_ref: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.resolution, Resolution):
            raise IdentityUnavailable("qualified credential resolution required")
        if type(self.expires_at_ms) is not int or self.expires_at_ms < 0:
            raise IdentityUnavailable("authoritative credential expiry required")


@dataclass(frozen=True, slots=True, repr=False)
class SessionState(CredentialState):
    """Backend composition facts, never a parallel BrowserSessionEvidence DTO.

    The session reference must be the actual authority binding reference, not
    a SessionView display handle. This class cannot qualify its provenance.
    All fields are explicit, including nullable MFA; there are no defaults.
    """

    session_ref: str
    mfa_at_ms: int | None

    def __post_init__(self) -> None:
        CredentialState.__post_init__(self)
        if (
            type(self.session_ref) is not str
            or not self.session_ref
            or self.session_ref != self.session_ref.strip()
            or re.fullmatch(r"[0-9a-fA-F]{12}", self.session_ref)
        ):
            raise IdentityUnavailable(
                "authoritative session binding reference required"
            )
        if self.mfa_at_ms is not None and (
            type(self.mfa_at_ms) is not int or self.mfa_at_ms < 0
        ):
            raise IdentityUnavailable("authoritative session MFA timestamp required")


class CredentialAuthority(Protocol):
    async def resolve_credential(self, credential: str) -> CredentialState:
        """Verify the exact credential and return current policy and source expiry."""
        ...


class SessionAuthority(Protocol):
    async def resolve_session(self, credential: str) -> SessionState:
        """Verify current session including revocation, rotation and expiry."""
        ...


class SigningKeyStore(Protocol):
    def get(self, name: str) -> str | None:
        """Read an existing secret-backed issuer key ring; never create one."""
        ...


class VerifiedToken(Protocol):
    """Verified claim snapshot; live revalidation is an optional owner feature."""

    @property
    def claims(self) -> Mapping[str, Any]: ...


VerifyToken = Callable[[str], Awaitable[VerifiedToken]]


class BrowserAdmissionPort(Protocol):
    """One browser request's admission, as served code may hold it.

    The composition root qualifies the concrete admission before it hands this
    port to a served package; served code never checks or builds the concrete
    type itself.
    """

    def request(
        self, scope: Mapping[str, Any]
    ) -> AbstractAsyncContextManager[Mapping[str, Any]]:
        """Admit ``scope`` and yield the forwarded scope for its whole lifetime."""
        ...


#: Read the browser session cookie from an ASGI scope: ``None`` when absent,
#: :class:`PermissionError` when a presented cookie is invalid or ambiguous.
SessionCookieReader = Callable[[Mapping[str, Any]], str | None]


class BrowserBoundaryFactory(Protocol):
    """Trusted process-root constructor, never selected by request input."""

    def __call__(
        self,
        invocation: Any,
        client_factory: Callable[[], Awaitable[Any]],
        *,
        graph: str,
        tenant: str,
    ) -> Any: ...


@dataclass(frozen=True, slots=True)
class IdentityLifecycle:
    """Process-lifetime identity work that the composition root injects.

    ``start`` runs after the process authority is minted and ``stop`` at
    shutdown. The served process uses it to reconcile arbora's own OAuth
    client contract (ARBORA-IDENTITY-R030.4) without importing the concrete
    identity runtime.
    """

    start: Callable[[IdentityContract], object]
    stop: Callable[[IdentityContract], None]


class IdentityAdminPort(Protocol):
    """Identity administration over the engine (ARBORA-IDENTITY-R018.1).

    ``identity`` sends one engine ``Identity`` request over the caller-bound
    ``client`` and returns the value of the ``expect`` reply kind. An engine
    refusal raises an exception that carries its wire ``code``.
    """

    async def identity(
        self,
        client: Any,
        claims: Mapping[str, Any],
        family: str,
        op: str,
        request: Mapping[str, Any] | None = None,
        *,
        expect: str,
    ) -> Any: ...

    async def audit_verify(self, client: Any, claims: Mapping[str, Any]) -> Any:
        """Return the engine audit chain verdict."""
        ...


def engine_identity_admin(graph: str, answer_s: float = 5.0) -> IdentityAdminPort:
    """The engine-backed administration port, for the served composition.

    ``answer_s`` is how long one call may take. A host command waits longer than a
    page: making the password of the emergency account takes the engine seconds of
    computing, and many on a busy host.

    Served packages read the one port through here and never import the
    concrete class (ARBORA-IDENTITY-R018.1).
    """
    from .engine_admin import EngineIdentityAdmin

    return EngineIdentityAdmin(graph=graph, timeout_s=answer_s)


def token_cutoffs(
    connect: Callable[[], Awaitable[Any]],
    graph: str,
    process: Callable[[], Mapping[str, Any]],
) -> Any:
    """From when on people's tokens count (R055).

    Whoever reads and whoever writes must use the same process identity and graph: the
    records are private to them, and an absent record refuses nothing.
    """
    from .token_cutoffs import TokenCutoffs

    return TokenCutoffs(connect, graph, process)


def ending_tokens(admin: Any, cutoffs: Any) -> Any:
    """``admin``, which ends a person's tokens when it takes a right (R055).

    It also keeps apart who disabled a person: arbora or their directory (R062).
    """
    from .disabling import ENDED_EVENT, NAMESPACE, DisablingAdmin
    from .token_cutoffs import CutoffAdmin

    records = cutoffs.beside(NAMESPACE)
    return DisablingAdmin(
        CutoffAdmin(admin, cutoffs), records, audit=partial(records.audit, ENDED_EVENT)
    )


def identity_read_port(
    admin: Any, runtime: Any, service_claims: Any, tenant: str
) -> Any:
    """The directory of one tenant, read as the host service identity (R918.15)."""
    from .host_services import ServiceIdentityPort

    return ServiceIdentityPort(
        admin, runtime, service_claims, lambda: tenant, frozenset({"identity:read"})
    )


def provisioning_port(
    admin: Any, connect: Any, process: Callable[[], Mapping[str, Any]], user: str
) -> Any:
    """The administration port of one ``user``, ``scim`` or ``sync``, and of nobody else.

    SCIM speaks for the directory itself, which can take back what it did. The sync is a
    job of arbora that only disables, so an administrator ends that.
    """
    from .host_services import SCIM_CALLS, SYNC_CALLS, ProvisioningPort

    calls = {"scim": SCIM_CALLS, "sync": SYNC_CALLS}[user]
    sides = {"scim": admin.for_directory, "sync": lambda: admin}
    return ProvisioningPort(sides[user](), connect, process, calls)


def scim_people(
    connect: Callable[[], Awaitable[Any]],
    graph: str,
    process: Callable[[], Mapping[str, Any]],
) -> Any:
    """Whom each directory named over SCIM, kept by arbora's process (R011.3)."""
    from .process_records import ProcessRecords
    from .scim_people import NAMESPACE, ScimPeople

    return ScimPeople(ProcessRecords(NAMESPACE, connect, graph, process))


def scim_ports_from_store(store: Any, port: Any, people: Any) -> Any:
    """The SCIM ports of the host, or ``None`` when no credential is delivered (R011.2.4)."""
    from .host_services import scim_ports_from_store as build

    return build(store, port, people)


def directory_sync_service(
    read: Callable[..., Any],
    port: Any,
    clock: Any,
    directory_factory: Callable[[], Any],
) -> Any:
    """The ``identity.directory_sync`` job when LDAPS is configured, else ``None``."""
    from .host_services import directory_sync_service as build

    return build(read, port, clock, directory_factory)


def scm_ingress_from_settings(
    as_process: Any, graph: str, *, clock_ms: Callable[[], int]
) -> Any:
    """The signed code-host ingress admitter when sources are configured, else ``None``."""
    from .signed_ingress import scm_ingress_from_settings as build

    return build(as_process, graph, clock_ms=clock_ms)


def configured_scm_sources() -> dict[str, Any]:
    """The code-host sources the host is configured with, by connector id."""
    from .signed_ingress import configured_sources

    return configured_sources()


def ldap_directory(*, base_dn: str, password: Callable[[], str]) -> Any:
    """The production LDAPS directory transport of the sync job (R010.2.2)."""
    from .ldap_directory import LdapDirectory

    return LdapDirectory(base_dn=base_dn, password=password)


def web_sign_in(config: Any) -> bool:
    """Complete the settings of the browser sign-in, or refuse the start."""
    from .web_client import web_sign_in as complete

    return complete(config)


def kept_plan_seal_key() -> bytes:
    """The installation's key for the arguments of held calls (ARBORA-IDENTITY-R056.1)."""
    from .own_keys import plan_seal_key

    return plan_seal_key()


def issuer_public_keys() -> dict[str, Any] | None:
    """The public keys of arbora's own tokens; ``None`` when they can not be read.

    Anybody may ask, so the key store is read once in five seconds at most.
    """
    return _issuer_keys(int(time.monotonic() // 5))


@lru_cache(maxsize=1)
def _issuer_keys(_now: int) -> dict[str, Any] | None:
    from .engine import IdentityUnavailable
    from .own_keys import own_key_store, published_keys

    try:
        return published_keys(own_key_store())
    except IdentityUnavailable:
        return None


def bind_actor_exchange(fleet: Any) -> bool:
    """Bind the fleet's delegated-identity exchange from the deployment (R028.3)."""
    from .actor_exchange_composition import bind_actor_exchange as bind

    return bind(fleet)


async def record_session_open(*args: Any, **kwargs: Any) -> Any:
    """Record one hosted ``ClientSession`` at session open (ARBORA-IDENTITY-R026.2)."""
    from .client_session import record_session_open as record

    return await record(*args, **kwargs)
