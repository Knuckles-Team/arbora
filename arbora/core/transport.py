"""Arbora outbound HTTP clients and TLS profile resolution.

Every outbound client Arbora builds comes from this module. A client sends a
Arbora ``User-Agent``, ignores proxy variables from the environment, refuses
disabled certificate verification and an unbounded timeout, and, when asked,
checks each destination against the SDK egress policy before it sends, also the address
that its name resolves to.
TLS profiles resolve through :func:`scion_sdk.tls.resolve_tls_profile`.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from scion_sdk.http.egress import (
    AsyncDnsPinnedEgressTransport,
    DnsPinnedEgressTransport,
    EgressOptions,
    check_egress_destination,
)
from scion_sdk.http.egress_policy import EgressPolicyError
from scion_sdk.tls.resolve import (
    resolve_tls_profile as _sdk_resolve_tls_profile,
)

from arbora.core.environment import environment_view, read_env

__all__ = [
    "advertised_self_hosts",
    "host_of",
    "is_self_url",
    "DEFAULT_HTTP_TIMEOUT_S",
    "create_async_http_client",
    "create_http_client",
    "is_loopback_url",
    "resolve_configured_tls_profile",
    "resolve_tls_profile",
    "standard_headers",
    "tls_environment_from_config",
]

DEFAULT_HTTP_TIMEOUT_S = 30.0
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


@lru_cache(maxsize=1)
def _package_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("arbora")
    except PackageNotFoundError:  # a version lookup never breaks a client
        return "0"


#: Names what to change; the address of the proxy stays out of it.
PROXY_REFUSED = (
    "PROXY_NOT_ALLOWED: a client that checks the address of each request can not go "
    "through a proxy; take the proxy out of the TLS profile of this service, and send the "
    "traffic of this host through an egress gateway"
)


def standard_headers() -> dict[str, str]:
    """The headers every outbound Arbora call carries."""
    return {"User-Agent": f"arbora/{_package_version()}"}


def is_loopback_url(url: str) -> bool:
    """True when ``url`` names a loopback host."""
    host = (urlsplit(str(url)).hostname or "").lower()
    return host in _LOOPBACK_HOSTS or host.startswith("127.")


def advertised_self_hosts() -> set[str]:
    """The named hosts that address this process: ``MCP_ALLOWED_HOSTS`` and a concrete bind ``HOST``."""

    hosts = {
        token.strip().lower()
        for token in str(read_env("MCP_ALLOWED_HOSTS", "") or "")
        .replace(",", " ")
        .split()
        if token.strip()
    }
    bind = str(read_env("HOST", "") or "").strip().lower()
    if bind and bind not in {"0.0.0.0", "::", "[::]", "*"}:  # nosec B104 - wildcard names, not a bind
        hosts.add(bind)
    return hosts - _LOOPBACK_HOSTS


def host_of(url: str) -> str:
    """The host that ``url`` names; empty for one that can not be read."""
    try:
        return (urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""


def is_self_url(url: str) -> bool:
    """True when ``url`` names one of this process's advertised hosts, on any port."""
    host = host_of(url)
    return bool(host) and host in advertised_self_hosts()


def _client_kwargs(
    timeout: Any, verify: Any, headers: Mapping[str, str] | None, extra: dict[str, Any]
) -> dict[str, Any]:
    if timeout is None:
        raise ValueError("an outbound client needs a finite timeout")
    if verify is False:
        raise ValueError("an outbound client never disables certificate verification")
    merged = {**standard_headers(), **dict(headers or {})}
    kwargs: dict[str, Any] = {
        "timeout": timeout,
        "headers": merged,
        "trust_env": False,
        **extra,
    }
    if "transport" not in kwargs:
        kwargs["verify"] = verify
    return kwargs


def refuse_proxy(client: Mapping[str, Any]) -> None:
    """A proxy resolves and dials for itself, so nobody could judge the address."""
    if client.get("proxy") or client.get("mounts"):
        raise EgressPolicyError(PROXY_REFUSED)


def _egress(
    pin_egress: bool,
    allowed_private_hosts: Collection[str],
    allow_loopback: bool,
    client: Mapping[str, Any],
) -> EgressOptions | None:
    if not pin_egress:
        return None
    refuse_proxy(client)
    return EgressOptions(
        pin_egress=True,
        allowed_private_hosts=tuple(allowed_private_hosts),
        allow_loopback=allow_loopback,
    )


def _is_named(host: str, options: EgressOptions) -> bool:
    """Whether the operator named this very host; it is then dialled as it is."""
    named = {item.lower().rstrip(".") for item in options.allowed_private_hosts}
    return host.lower().rstrip(".") in named


def _copy(request: httpx.Request) -> httpx.Request:
    """The request for the pinned transport, which writes the dialled address into it.

    The caller builds a redirect, or the next try after a new login, from its own request,
    so that one keeps the address by its name.
    """
    return httpx.Request(
        request.method,
        request.url,
        headers=request.headers,
        stream=request.stream,
        extensions=dict(request.extensions),
    )


class _CheckedTransport(httpx.BaseTransport):
    """Checks the host of each request, and of an unnamed one the address it resolves to.

    A public name can point to a private address, and ``127.1`` is a loopback address that
    does not look like one. So the name is resolved once, judged, and only that address is
    dialled (ARBORA-FLEET-R101.49).
    """

    def __init__(self, inner: httpx.BaseTransport, options: EgressOptions) -> None:
        self._inner = inner
        self._options = options
        self._pinned = DnsPinnedEgressTransport(
            inner, allow_loopback=options.allow_loopback
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        check_egress_destination(request.url.host, self._options)
        way, sent = self._way_for(request)
        return way.handle_request(sent)

    def _way_for(
        self, request: httpx.Request
    ) -> tuple[httpx.BaseTransport, httpx.Request]:
        if _is_named(request.url.host, self._options):
            return self._inner, request
        return self._pinned, _copy(request)

    def close(self) -> None:
        self._inner.close()


class _AsyncCheckedTransport(httpx.AsyncBaseTransport):
    """The asynchronous :class:`_CheckedTransport`."""

    def __init__(self, inner: httpx.AsyncBaseTransport, options: EgressOptions) -> None:
        self._inner = inner
        self._options = options
        self._pinned = AsyncDnsPinnedEgressTransport(
            inner, allow_loopback=options.allow_loopback
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        check_egress_destination(request.url.host, self._options)
        way, sent = self._way_for(request)
        return await way.handle_async_request(sent)

    def _way_for(
        self, request: httpx.Request
    ) -> tuple[httpx.AsyncBaseTransport, httpx.Request]:
        if _is_named(request.url.host, self._options):
            return self._inner, request
        return self._pinned, _copy(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def checked_async_transport(
    allowed_private_hosts: Collection[str] = (),
) -> httpx.AsyncBaseTransport:
    """The transport of :func:`create_async_http_client` with pinned addresses alone."""
    options = EgressOptions(
        pin_egress=True, allowed_private_hosts=tuple(allowed_private_hosts)
    )
    return _AsyncCheckedTransport(httpx.AsyncHTTPTransport(), options)


def create_http_client(
    *,
    timeout: float | httpx.Timeout = DEFAULT_HTTP_TIMEOUT_S,
    verify: Any = True,
    headers: Mapping[str, str] | None = None,
    pin_egress: bool = False,
    allowed_private_hosts: Collection[str] = (),
    allow_loopback: bool = False,
    **httpx_kwargs: Any,
) -> httpx.Client:
    """A synchronous outbound client (see the module docstring)."""
    kwargs = _client_kwargs(timeout, verify, headers, httpx_kwargs)
    options = _egress(
        pin_egress,
        allowed_private_hosts,
        allow_loopback,
        kwargs,
    )
    if options is not None:
        inner = kwargs.pop("transport", None) or httpx.HTTPTransport(verify=verify)
        kwargs["transport"] = _CheckedTransport(inner, options)
    return httpx.Client(**kwargs)


def create_async_http_client(
    *,
    timeout: float | httpx.Timeout = DEFAULT_HTTP_TIMEOUT_S,
    verify: Any = True,
    headers: Mapping[str, str] | None = None,
    pin_egress: bool = False,
    allowed_private_hosts: Collection[str] = (),
    allow_loopback: bool = False,
    **httpx_kwargs: Any,
) -> httpx.AsyncClient:
    """An asynchronous outbound client; see :func:`create_http_client`."""
    kwargs = _client_kwargs(timeout, verify, headers, httpx_kwargs)
    options = _egress(
        pin_egress,
        allowed_private_hosts,
        allow_loopback,
        kwargs,
    )
    if options is not None:
        inner = kwargs.pop("transport", None) or httpx.AsyncHTTPTransport(verify=verify)
        kwargs["transport"] = _AsyncCheckedTransport(inner, options)
    return httpx.AsyncClient(**kwargs)


def resolve_tls_profile(
    service: str,
    *,
    profile_name: str | None = None,
    profile_ref: str | None = None,
    profile: Mapping[str, Any] | None = None,
    destination_root: Path | None = None,
    **_unused: Any,
) -> Any:
    """Resolve ``service``'s TLS profile through the SDK resolver."""
    return _sdk_resolve_tls_profile(
        service,
        profile_name=profile_name or None,
        profile_ref=profile_ref or None,
        profile=profile,
        runtime_root=destination_root,
    )


def resolve_configured_tls_profile(
    service: str,
    *,
    profile_name: str | None = None,
    profile_ref: str | None = None,
    profile: Mapping[str, Any] | None = None,
    destination_root: Path | None = None,
    **_unused: Any,
) -> Any:
    """Resolve ``service``'s TLS profile from the process settings."""
    return resolve_tls_profile(
        service,
        profile_name=profile_name,
        profile_ref=profile_ref,
        profile=profile,
        destination_root=destination_root,
    )


def tls_environment_from_config(
    config: Any = None, *, base_environ: Mapping[str, str] | None = None
) -> dict[str, str]:
    """The TLS selectors a resolver reads: the process environment."""
    del config
    return dict(environment_view(base_environ))
