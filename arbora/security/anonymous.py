"""Explicit tokenless loopback admission (ARBORA-IDENTITY-R004.3).

This is a deployment mode, never an authentication fallback. Anonymous
provenance is kept distinct from verified credentials throughout dispatch.
"""

from __future__ import annotations

import atexit
import ipaddress
import shlex
from argparse import Namespace
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any
from urllib.parse import quote, urlsplit

from arbora.core.agent_names import PUBLIC_CARD_PATH
from arbora.core.settings import RuntimeConfig
from arbora.security.key_cache import JwksCache
from arbora.security.local_access import LocalAccess, LocalSecretRequired, serving
from arbora.security.signed_ingress import SignedIngressSlot

PRINCIPAL = "anonymous"
TENANT = "local"
POLICY = "no-auth"
AUDIENCE = "medulla"
_ACTIVE_MODE: str | None = None
_ACCESS: LocalAccess | None = None
#: The command that starts this arbora again, for the person whom no page can answer.
_COMMAND = "arbora --transport stdio"

#: The operator's list of Host names; it is what permits a non-loopback bind.
HOSTS_KEY = "ARBORA_AUTH_NONE_HOSTS"
_WIDE_HOSTS: frozenset[str] = frozenset()
PLAIN_HTTP_RISK = (
    "Over plain HTTP, whoever can read the network traffic gets the local secret and "
    "with it full access: publish the port on this computer's loopback only, or "
    "configure a sign-in."
)

#: The one line a start prints when the listener reaches beyond this computer.
WIDE_REACH = (
    "whoever reaches this address with the local secret is administrator. "
    + PLAIN_HTTP_RISK
)

#: Answered without the local secret: a liveness word and nothing else.
_OPEN_GETS = frozenset({"/health", "/health/ready", PUBLIC_CARD_PATH})
#: A page exchanges its one-time code here for its own session value.
EXCHANGE_PATH = "/local/session"
#: Where the admission of a request is recorded for the operation adapters.
ADMISSION_KEY = "arbora.admission"


def enabled() -> bool:
    return _ACTIVE_MODE == "none"


BANNER = "Arbora is running in unsecured loopback mode."


def indicator(runtime: RuntimeConfig) -> dict[str, str]:
    """The unsecured-mode indicator read by MCP ``initialize`` and ``ops.doctor``.

    Empty outside none mode. ``doctor_check`` is ``fail`` when the exposure
    acknowledgement is set, because anyone who can reach the port is then an
    administrator, and ``warn`` otherwise (ARBORA-IDENTITY-R004.2).
    """
    from arbora.core.environment import read_env

    if runtime.arbora_auth_mode != "none":
        return {}
    exposed = bool(read_env("ARBORA_AUTH_NONE_EXPOSE"))
    return {
        "mode": "anonymous_local",
        "principal": PRINCIPAL,
        "banner": BANNER,
        "doctor_check": "fail" if exposed else "warn",
    }


def loopback(value: str) -> bool:
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def validate_startup(args: Any, runtime: RuntimeConfig) -> None:
    """Reject unsafe or ambiguous anonymous configuration before minting state."""
    global _ACTIVE_MODE, _COMMAND
    mode = runtime.arbora_auth_mode
    if _ACTIVE_MODE is not None and _ACTIVE_MODE != mode:
        raise ValueError("Authentication mode changes require a new serving process")
    if mode != "none":
        _ACTIVE_MODE = mode
        return
    _validate_transport(args)
    validate_configuration(runtime)
    _require_local_profile(runtime)

    _ACTIVE_MODE, _COMMAND = mode, _own_command(args)
    _serve_local_access(args)
    _announce()


def _announce() -> None:
    """One warning at every start: there is no sign-in, and how far that reaches."""
    import logging

    reach = WIDE_REACH if _WIDE_HOSTS else "loopback access only"
    logging.getLogger(__name__).warning(
        "UNSECURED local anonymous mode: no sign-in, %s", reach
    )


def _own_command(args: Any) -> str:
    if getattr(args, "transport", "stdio") == "stdio":
        return "arbora --transport stdio"
    host, port = getattr(args, "host", "127.0.0.1"), int(getattr(args, "port", 8000))
    return (
        f"arbora --transport streamable-http --host {host} --port {port} "
        "--auth-type none"
    )


def _serve_local_access(args: Any) -> None:
    """Write this serving process's secret; stdio alone has no listener for one."""
    global _ACCESS
    if _ACCESS is not None or getattr(args, "transport", "stdio") == "stdio":
        return
    _ACCESS = LocalAccess(int(getattr(args, "port", 8000)))
    atexit.register(_ACCESS.close)


def serve_page(port: int, *, full: bool = True) -> None:
    """Let the web page's listener on ``port`` admit the local person too."""
    if _ACCESS is None:
        _serve_local_access(Namespace(transport="http", port=port))
    access = local_access()
    access.also_serve(port)
    access.note_page(port, full=full)


@contextmanager
def page_served(port: int, *, full: bool) -> Iterator[None]:
    """The page's listener on ``port``; afterwards no refusal names the page any more."""
    serve_page(port, full=full)
    try:
        yield
    finally:
        local_access().forget_page()


def page_port() -> str:
    """The port of this process's page as text, or empty: with sign-in there is none."""
    page = _ACCESS.page if _ACCESS is not None else None
    return str(page.port) if page is not None else ""


def another_page(asked_at: int) -> bool:
    """Whether another arbora that still runs asked this on its own page."""
    if _ACCESS is None or _ACCESS.serves(asked_at):
        return False
    return serving(asked_at)


_ON_THE_PAGE = (
    "the person runs the open_command on this computer, not the program that asks, and "
    "decides on the page of this arbora. Then send the same call again with the same plan"
)
_INSTALL = "pip install 'arbora[overstory]'"
_NO_PAGE = (
    "no page of this arbora runs, so nobody can decide this. The person installs the "
    "web interface with the install_command if it is missing, and starts arbora again "
    "with the start_command"
)


def how_to_decide(approval_id: str) -> dict[str, str]:
    """Where the person decides about a call that a program of theirs has asked for.

    The page is the one of this process: no other process can check its decisions.
    """
    page = _ACCESS.page if _ACCESS is not None else None
    if page is None:
        return {
            "next_step": _NO_PAGE,
            "install_command": _INSTALL,
            "start_command": _COMMAND,
        }
    return {
        "next_step": _ON_THE_PAGE,
        "console_url": f"/console/approve/{approval_id}",
        "open_command": f"arbora open --port {page.port} --approval {approval_id}",
    }


def how_to_connect(server: str) -> dict[str, str]:
    """Where the person connects their account at ``server`` (ARBORA-IDENTITY-R059.6)."""
    way = {"connect_url": f"/auth/connect?server={quote(server, safe='')}"}
    if not enabled():
        return way
    page = _ACCESS.page if _ACCESS is not None else None
    if page is None:
        return {"start_command": _COMMAND, "install_command": _INSTALL}
    command = f"arbora open --port {page.port} --connect {shlex.quote(server)}"
    return {**way, "open_command": command}


def listener_admitted(host: str) -> bool:
    """A listener on loopback, or on the wide bind this mode admits."""
    return host == "localhost" or loopback(host) or wide_bind()


def wide_bind() -> bool:
    """Whether a listener may leave loopback: the one answer for every door.

    It needs the mode without sign-in, the operator's Host list, and the local
    secret this process wrote and checks on every request.
    """
    return all((enabled(), _WIDE_HOSTS, _ACCESS is not None))


def listed_hosts() -> frozenset[str]:
    """The Host names a wide bind answers to; empty on loopback."""
    return _WIDE_HOSTS


def local_access() -> LocalAccess:
    """The secret holder of this process, or a refusal: without one nobody enters."""
    if _ACCESS is None:
        raise LocalSecretRequired("The local secret is required")
    return _ACCESS


def validate_configuration(runtime: RuntimeConfig) -> None:
    """The settings the login-free mode refuses, checked at start and by the doctor."""
    from arbora.security.settings import security_settings

    _validate_credentials(security_settings(runtime))
    _validate_engine_endpoints(runtime.graph_service_endpoints or ())


def _require_local_profile(runtime: RuntimeConfig) -> None:
    """A wide bind without sign-in is for the tiny, non-production shape only."""
    from arbora.core.production_profile import is_production_profile

    if not _WIDE_HOSTS:
        return
    if runtime.deployment_profile != "tiny" or is_production_profile():
        raise ValueError(f"A production profile refuses {HOSTS_KEY}")


def _listed_hosts() -> frozenset[str]:
    """The Host names of a non-loopback bind, or a refusal naming what is missing."""
    from arbora.core.environment import read_env

    listed = {
        name.strip().lower()
        for name in str(read_env(HOSTS_KEY) or "").split(",")
        if name.strip()
    }
    if not listed or any("*" in name for name in listed):
        raise ValueError(
            "Anonymous mode requires a literal loopback bind: start with "
            f"--host 127.0.0.1 (or ::1), list the Host names in {HOSTS_KEY} "
            "(no '*'), or configure a login"
        )
    return frozenset(listed)


def _take_host_list(args: Any) -> None:
    """A bind beyond loopback answers only the operator's Host names."""
    global _WIDE_HOSTS
    if loopback(str(getattr(args, "host", ""))):
        _WIDE_HOSTS = frozenset()
        return
    _WIDE_HOSTS = _listed_hosts()
    # The network listener takes exact Host names too: the same list.
    args.allowed_hosts = getattr(args, "allowed_hosts", None) or ",".join(
        sorted(_WIDE_HOSTS)
    )


def _validate_transport(args: Any) -> None:
    """Require an unproxied listener without transport credentials."""
    _take_host_list(args)
    if getattr(args, "auth_type", "none") != "none":
        raise ValueError("Anonymous mode conflicts with transport authentication")
    credential_options = (
        "static_tokens_ref",
        "token_jwks_uri",
        "token_issuer",
        "token_audience",
        "token_secret_ref",
        "token_public_key",
        "oauth_upstream_client_id",
        "oauth_upstream_client_secret",
        "oidc_client_id",
        "oidc_client_secret",
        "remote_auth_servers",
    )
    if any(getattr(args, field, None) for field in credential_options):
        raise ValueError("Anonymous mode conflicts with transport credentials")
    if getattr(args, "tls_terminated", False) or getattr(
        args, "trusted_proxy_cidrs", None
    ):
        raise ValueError("Anonymous mode does not admit reverse-proxy exposure")


def _validate_credentials(config: Any) -> None:
    """Keep configured identity and engine secrets out of tokenless mode."""
    from arbora.core.environment import read_env

    fields = (
        "auth_jwt_jwks_uri",
        "auth_jwt_issuer",
        "auth_jwt_audience",
        "kg_auth_token_ref",
        "kg_identity_oauth2",
    )
    if any(getattr(config, field, None) for field in fields):
        raise ValueError("Anonymous mode conflicts with credential configuration")
    if read_env("GRAPH_SERVICE_AUTH_SECRET") or read_env("MEDULLA_SIGNER_KEYS_JSON"):
        raise ValueError("Anonymous mode must not configure engine secrets")


def _validate_engine_endpoints(endpoints: Any) -> None:
    """Allow only local socket paths and literal loopback engine addresses."""
    for endpoint in endpoints:
        if str(endpoint).startswith(("unix://", "/")):
            continue
        parsed = urlsplit(
            str(endpoint) if "://" in str(endpoint) else "tcp://" + str(endpoint)
        )
        if not loopback(parsed.hostname or ""):
            raise ValueError("Anonymous mode requires a local engine endpoint")


def _request_headers(scope: Any) -> dict[str, str]:
    """The request's headers, refusing a repeated one that decides admission."""
    found: dict[str, str] = {}
    for key, value in scope.get("headers", ()):
        name = key.decode("latin-1").lower()
        if name in found and name in {"host", "origin", "authorization"}:
            raise PermissionError(f"One loopback {name.title()} is required")
        found[name] = value.decode("latin-1")
    return found


def _decisions_host() -> str | None:
    """The page for decisions is on loopback also where the listener is not."""
    page = _ACCESS.page if _ACCESS is not None else None
    return f"127.0.0.1:{page.port}" if page and not page.full else None


def _beyond_loopback(host: str) -> bool:
    return bool(_WIDE_HOSTS) and host != _decisions_host()


def _check_caller(scope: Any, headers: dict[str, str]) -> None:
    """A loopback caller and Host, or on a wide bind a listed Host.

    On a wide bind the address of a caller proves nothing either way; the secret does.
    """
    host = headers.get("host")
    if host is None:
        raise PermissionError("One loopback Host is required")
    if _beyond_loopback(host):
        if host.lower() not in _WIDE_HOSTS:
            raise PermissionError("Anonymous Host is not listed")
        return
    peer = scope.get("client") or ()
    if not peer or not loopback(str(peer[0])):
        raise PermissionError("Anonymous requests require a loopback peer")
    _validate_host(host)


def check_ingress(scope: Any) -> dict[str, str]:
    """An admitted caller and Host, and no other site's page."""
    if not enabled():
        raise PermissionError("Anonymous mode is not configured")
    headers = _request_headers(scope)
    _check_caller(scope, headers)
    host = headers["host"]
    origin = headers.get("origin")
    if origin is not None and origin != f"{scope.get('scheme', 'http')}://{host}":
        raise PermissionError("Requests from another origin are refused")
    if headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
        raise PermissionError("Requests from another site are refused")
    return headers


def _can_repeat(scope: Any) -> str:
    """The path of a request that a page also sends by a timer, else empty."""
    path = str(scope.get("path", ""))
    reads = scope.get("method", "GET") in {"GET", "HEAD"}
    return path if reads or path.startswith("/api/v1/ops/") else ""


def validate_request(scope: Any) -> str:
    """How this request proved it is the local person: ``secret`` or ``page``.

    The answer is also written to the scope, over anything already there. A
    liveness read needs no proof and is recorded as ``open``.
    """
    scope.pop(ADMISSION_KEY, None)
    headers = check_ingress(scope)
    if scope.get("method") == "GET" and scope.get("path") in _OPEN_GETS:
        admission = "open"
    else:
        admission = local_access().admit(headers, repeated=_can_repeat(scope))
    scope[ADMISSION_KEY] = admission
    return admission


def _validate_host(authority: str) -> None:
    """Validate Host syntax before accepting its loopback destination."""
    if any(c in authority for c in "/@?#\\") or any(c.isspace() for c in authority):
        raise PermissionError("Invalid anonymous Host authority")
    try:
        parsed = urlsplit("http://" + authority)
        host = parsed.hostname
        _ = parsed.port
    except ValueError as exc:
        raise PermissionError("Invalid anonymous Host") from exc
    if host != "localhost" and not loopback(host or ""):
        raise PermissionError("Anonymous Host must be loopback")


def admitted_actor(actor: Any) -> bool:
    from arbora.security.actor_context import ActorType

    return (
        actor is not None
        and enabled()
        and getattr(actor, "authority_mode", "verified") == "none"
        and actor.authenticated is False
        and actor.actor_type == ActorType.ANONYMOUS
        and _local_actor_authority(actor)
    )


def _local_actor_authority(actor: Any) -> bool:
    """Anonymous authority has fixed identity and no roles or credential lease."""
    return (
        not actor.roles
        and not actor.groups
        and actor.actor_id == PRINCIPAL
        and actor.tenant_id == TENANT
        and not actor.credential_expires_at
        and actor.credential_lease is None
    )


def validate_session(value: Any) -> None:
    from arbora.security.scope_registry import scope_classes

    classes = scope_classes()
    if (
        not admitted_actor(value.actor)
        or value.tenant != TENANT
        or value.policy_version != POLICY
        or value.audience != AUDIENCE
        or any(classes.get(scope) is None for scope in value.scopes)
    ):
        raise PermissionError("Anonymous session authority is invalid")


def _scopes(approver: bool) -> frozenset[str]:
    """Every registered scope, with or without those that decide approvals."""
    from arbora.security.scope_registry import scope_classes

    return frozenset(
        name for name, kind in scope_classes().items() if approver or kind != "approver"
    )


def person_session(admission: str) -> Any:
    """The session of one HTTP request that proved itself as the local person.

    Only such a request may hold the scopes that decide approvals. Every other
    session of this mode (process, stdio, background work, runs) is without them.
    """
    base = session()
    if admission not in {"secret", "page"}:
        return base
    return replace(base, scopes=_scopes(approver=True))


def session() -> Any:
    if not enabled():
        raise PermissionError("Anonymous mode is not configured")
    from medulla.tenancy import tenant_graph_name

    from arbora.security.actor_context import ActorContext, ActorType, SessionUse
    from arbora.security.session import GraphSession

    scopes = _scopes(approver=False)
    actor = ActorContext(
        actor_id=PRINCIPAL,
        actor_type=ActorType.ANONYMOUS,
        tenant_id=TENANT,
        authenticated=False,
        authority_mode="none",
        used_by=SessionUse.REQUEST,
    )
    return GraphSession(
        actor=actor,
        tenant=TENANT,
        graph=tenant_graph_name(TENANT),
        scopes=scopes,
        policy_version=POLICY,
        audience=AUDIENCE,
    )


def session_context(value: Any) -> dict[str, Any]:
    """Anonymous descriptive routing metadata, or verified wire claims.

    Anonymous metadata is never forwarded as an EG verified context.
    """
    if not admitted_actor(getattr(value, "actor", None)):
        return value.engine_verified_context()
    validate_session(value)
    value.ensure_authority_current()
    return {
        "principal": PRINCIPAL,
        "tenant": TENANT,
        "agent_id": PRINCIPAL,
        "audience": AUDIENCE,
        "policy_version": POLICY,
        "roles": [],
        "scopes": sorted(value.scopes),
        "delegation": [],
        "auth_mode": "none",
    }


def client_scope(client: Any, context: Any) -> Any:
    """Never pass anonymous metadata to the verified-context carrier."""
    import contextlib

    if context.get("auth_mode") == "none":
        if (
            not enabled()
            or getattr(client, "authenticated", None) is not False
            or context.get("principal") != PRINCIPAL
            or context.get("tenant") != TENANT
        ):
            raise PermissionError("Anonymous client mode mismatch")
        return contextlib.nullcontext()
    if getattr(client, "authenticated", None) is False:
        raise PermissionError("Verified authority cannot use anonymous transport")
    return client.use_verified_context(context)


def network_run_kwargs(
    kwargs: dict[str, Any], keys: JwksCache, ingress: SignedIngressSlot
) -> dict[str, Any]:
    """Compose Arbora admission around the SDK-owned network boundary."""
    if not enabled():
        return kwargs
    from starlette.middleware import Middleware

    from arbora.security.request_identity import ActorIdentityMiddleware

    return {
        **kwargs,
        "middleware": [
            Middleware(ActorIdentityMiddleware, keys=keys, ingress=ingress),
            *kwargs.get("middleware", ()),
        ],
    }
