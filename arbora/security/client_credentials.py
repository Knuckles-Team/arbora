#!/usr/bin/python
"""Outbound child-auth provider for the MCP multiplexer (CONCEPT:MERISTEM-OS.identity.so-jwt-protected-children).

The multiplexer aggregates many child MCP servers. When a child enforces auth (JWT
bearer, or a reverse proxy demanding HTTP Basic) the multiplexer must present a
valid credential or its calls are rejected (401). Children are configured per-entry
in ``mcp_config.json`` and historically carried no ``Authorization`` header, so
flipping a child to enforce auth made it unreachable through the multiplexer.

This module gives the multiplexer ONE service identity, in one of three schemes,
selected by ``MCP_CLIENT_AUTH``:

  * ``oidc-client-credentials`` — mint an OIDC provider service token via the
    OAuth2 ``client_credentials`` grant (with the audience the child verifies),
    cache it, refresh it before
    expiry, and attach ``Authorization: Bearer <token>`` to every remote child that
    does not declare its own header.
  * ``basic`` — attach a static ``Authorization: Basic <base64(user:pass)>`` from
    ``MCP_BASIC_AUTH_USERNAME`` and the referenced password (for a child, or an
    upstream proxy, that authenticates with HTTP Basic rather than a bearer token).
  * ``rotating-file-bearer`` — re-read ``Authorization: Bearer <token>`` from a
    local file on EVERY outbound request (CONCEPT:MERISTEM-OS.identity.rotating-file-bearer,
    BUG-051). For a remote MCP server whose bearer is minted by an OUT-OF-PROCESS
    refresh daemon (e.g. ``services/arbora-token-refresh/refresh-arbora-token.sh``,
    a cron-driven client-credentials mint this process has no control over), a
    header baked in once at connect/construction time goes stale the moment the
    daemon rotates the file — the connection keeps presenting the OLD token until
    something reconnects it. Reading the file fresh on every request instead
    renews the credential IN-BAND, inside the SAME long-lived session, with no
    reconnect: the daemon's next scheduled write is picked up by the very next
    call. This module makes it a first-class, tested primitive any
    meristem-built MCP client can select via config.

Either way the credential is never applied over a child's explicit ``Authorization``
header. Once a service-auth mode is selected, incomplete configuration or a mint
failure aborts the outbound request; it never silently becomes anonymous. Unset
(``MCP_CLIENT_AUTH=none``, the default) makes every helper an inert no-op.

Configuration (env):
  MCP_CLIENT_AUTH        = oidc-client-credentials | basic | rotating-file-bearer | none   # scheme (default none)
  # --- oidc-client-credentials ---
  OIDC_CLIENT_ID         = <runtime client identifier>
  OIDC_CLIENT_SECRET_REF = <runtime secret reference> # required
  OIDC_AUDIENCE          = <child verifier audience>
  OIDC_TOKEN_URL         = https://<identity-provider>/oauth2/token
  OIDC_ISSUER            = https://<identity-provider> # discovery alternative
  OIDC_SCOPE             = <space-separated>          # optional
  OIDC_TLS_PROFILE[_REF] = <runtime TLS profile>     # private trust and optional mTLS
  # --- basic ---
  MCP_BASIC_AUTH_USERNAME     = <runtime user>
  MCP_BASIC_AUTH_PASSWORD_REF = <runtime secret reference> # required
  # --- rotating-file-bearer ---
  MCP_BEARER_TOKEN_FILE       = <local path to a mode-0600 file holding just the token>
"""

from __future__ import annotations

import base64
import functools
import json
import re
import stat
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

import anyio
import httpx
from fastmcp.utilities.logging import get_logger

from arbora.core.environment import read_env, read_reference
from arbora.core.settings import RuntimeConfig
from arbora.security.log_redaction import redact_for_log
from arbora.security.named_secrets import OPERATOR, read_named

logger = get_logger(name="MultiplexerClientAuth")

# Recognized MCP_CLIENT_AUTH schemes.
_MODE_OIDC = "oidc-client-credentials"
_MODE_BASIC = "basic"
_MODE_ROTATING_FILE_BEARER = "rotating-file-bearer"
_MODE_NONE = "none"

_MAX_BEARER_FILE_BYTES = 65_536

# Refresh this many seconds before the token actually expires.
_EXPIRY_SKEW_S = 30.0

# Floor for the derived child-session lifetime — never recycle a child more
# aggressively than this even if the IdP hands out a pathologically short TTL.
_MIN_SESSION_MAX_AGE = 20.0

# Fallback access-token lifetime (s) assumed before the first mint reveals the
# IdP's real ``expires_in`` — a conservative middle value.
_DEFAULT_TOKEN_TTL_S = 300.0
_MAX_TOKEN_RESPONSE_BYTES = 1024 * 1024
_SECRET_REF_RE = re.compile(r"^(?:env|secret|vault)://[A-Za-z0-9_./#-]+$")


def _configured_text(name: str) -> str:
    """Read one canonical AgentConfig/XDG projection as normalized text."""
    return str(read_env(name, "") or "").strip()


def _runtime_secret_reference(ref_name: str) -> str | None:
    """Return one validated reference without resolving credential material."""
    ref = _configured_text(ref_name)
    if not ref:
        return None
    if len(ref) > 2_048 or not _SECRET_REF_RE.fullmatch(ref):
        raise RuntimeError("outbound MCP credential reference is invalid")
    return ref


def _resolve_env_secret(target: str) -> str:
    """Resolve an ``env://`` secret reference from this process's own environment.

    Environment references are already materialized at the process boundary.
    Resolving them must not construct the durable secret backend: doing so
    can recursively autostart an engine merely to read this process's own
    environment.
    """
    if not target or target[0].isdigit() or not target.replace("_", "a").isalnum():
        raise RuntimeError("outbound MCP credential reference is invalid")
    return str(read_reference(target))


def _resolve_vault_secret(ref: str) -> str:
    """Resolve a non-``env://`` secret reference through the secrets backend."""
    from arbora.security.secrets import create_secrets_client

    return str(read_named(ref, OPERATOR, create_secrets_client().resolve_ref) or "")


def _validate_secret_value(value: str) -> str | None:
    """Return ``value`` if non-empty and safe, else None; raises if unsafe."""
    if not value:
        return None
    if len(value) > 16_384 or any(character in value for character in "\r\n\x00"):
        raise RuntimeError("outbound MCP credential is invalid")
    return value


def _resolve_runtime_secret(ref_name: str) -> str | None:
    """Resolve a referenced credential only at the outbound request boundary."""
    ref = _runtime_secret_reference(ref_name)
    if not ref:
        return None
    scheme, _, target = ref.partition("://")
    value = (
        _resolve_env_secret(target) if scheme == "env" else _resolve_vault_secret(ref)
    )
    return _validate_secret_value(value)


def _auth_mode() -> str:
    """The configured outbound child-auth scheme.

    ``oidc-client-credentials`` | ``basic`` | ``rotating-file-bearer`` | ``none``.
    An unrecognized value is a configuration error; a typo must not silently
    disable authentication.
    """
    mode = str(read_env("MCP_CLIENT_AUTH", _MODE_NONE) or _MODE_NONE).strip().lower()
    if mode in (_MODE_OIDC, _MODE_BASIC, _MODE_ROTATING_FILE_BEARER, _MODE_NONE):
        return mode
    raise RuntimeError("MCP_CLIENT_AUTH has an unsupported value")


def _derive_token_url(config: RuntimeConfig) -> str | None:
    # Explicit pin wins (any provider, or discovery-less environments).
    explicit = _configured_text("OIDC_TOKEN_URL")
    if explicit:
        return explicit
    # Provider-agnostic (CONCEPT:MERISTEM-OS.identity.resolve-token-endpoint-from):
    # resolve the token endpoint from the explicitly configured issuer's OIDC
    # discovery document instead of borrowing an inbound-verifier setting.
    # ``OIDC_ISSUER`` may be a comma-separated multi-realm trust list (same
    # convention as the inbound JWT verifier's multi-realm support), but this
    # service's OWN outbound client-credentials identity is minted against
    # exactly one issuer — the primary (first) one.
    issuer = _configured_text("OIDC_ISSUER")
    if not issuer:
        return None
    primary_issuer = issuer.split(",", 1)[0].strip()
    if not primary_issuer:
        return None
    from arbora.security.oidc_discovery import token_endpoint_for

    return token_endpoint_for(primary_issuer, config)


def exchange_client_settings(config: RuntimeConfig) -> dict[str, str | None]:
    """The declared endpoint and client of an RFC 8693 token exchange.

    The token endpoint, client id and client secret come from the same declared
    settings as the service identity (``OIDC_TOKEN_URL`` or ``OIDC_ISSUER``,
    ``OIDC_CLIENT_ID``, ``OIDC_CLIENT_SECRET_REF``); the secret is resolved here,
    at the request boundary, and never stored.
    """
    return {
        "token_endpoint": _derive_token_url(config),
        "oidc_client_id": _configured_text("OIDC_CLIENT_ID") or None,
        "oidc_client_secret": _resolve_runtime_secret("OIDC_CLIENT_SECRET_REF"),
    }


def _invalid_oidc_text_fields(required: dict[str, str]) -> list[str]:
    """Which of the OIDC text fields exceed the length/control-char bounds."""
    return [
        name
        for name in ("OIDC_CLIENT_ID", "OIDC_AUDIENCE")
        if required[name]
        and (
            len(required[name]) > 4_096
            or any(character in required[name] for character in "\r\n\x00")
        )
    ]


def _oidc_config_problems() -> tuple[list[str], list[str]]:
    """Missing/invalid config names for ``oidc-client-credentials`` mode."""
    required = {
        "OIDC_CLIENT_ID": _configured_text("OIDC_CLIENT_ID"),
        "OIDC_CLIENT_SECRET_REF": _configured_text("OIDC_CLIENT_SECRET_REF"),
        "OIDC_AUDIENCE": _configured_text("OIDC_AUDIENCE"),
    }
    missing = [name for name, value in required.items() if not value]
    invalid = _invalid_oidc_text_fields(required)
    if not (_configured_text("OIDC_TOKEN_URL") or _configured_text("OIDC_ISSUER")):
        missing.append("OIDC_TOKEN_URL_OR_OIDC_ISSUER")
    try:
        _runtime_secret_reference("OIDC_CLIENT_SECRET_REF")
    except RuntimeError:
        invalid.append("OIDC_CLIENT_SECRET_REF")
    return missing, invalid


def _basic_config_problems() -> tuple[list[str], list[str]]:
    """Missing/invalid config names for ``basic`` mode."""
    missing: list[str] = []
    invalid: list[str] = []
    required = {
        "MCP_BASIC_AUTH_USERNAME": _configured_text("MCP_BASIC_AUTH_USERNAME"),
        "MCP_BASIC_AUTH_PASSWORD_REF": _configured_text("MCP_BASIC_AUTH_PASSWORD_REF"),
    }
    missing.extend(name for name, value in required.items() if not value)
    username = required["MCP_BASIC_AUTH_USERNAME"]
    if username and (
        len(username) > 4_096 or any(character in username for character in "\r\n\x00:")
    ):
        invalid.append("MCP_BASIC_AUTH_USERNAME")
    try:
        _runtime_secret_reference("MCP_BASIC_AUTH_PASSWORD_REF")
    except RuntimeError:
        invalid.append("MCP_BASIC_AUTH_PASSWORD_REF")
    return missing, invalid


def _rotating_file_bearer_config_problems() -> tuple[list[str], list[str]]:
    """Missing/invalid config names for ``rotating-file-bearer`` mode."""
    missing: list[str] = []
    invalid: list[str] = []
    path_text = _configured_text("MCP_BEARER_TOKEN_FILE")
    if not path_text:
        missing.append("MCP_BEARER_TOKEN_FILE")
    elif len(path_text) > 4_096 or any(
        character in path_text for character in "\r\n\x00"
    ):
        invalid.append("MCP_BEARER_TOKEN_FILE")
    return missing, invalid


_MODE_CONFIG_PROBLEM_CHECKS: Mapping[str, Callable[[], tuple[list[str], list[str]]]] = (
    MappingProxyType(
        {
            _MODE_OIDC: _oidc_config_problems,
            _MODE_BASIC: _basic_config_problems,
            _MODE_ROTATING_FILE_BEARER: _rotating_file_bearer_config_problems,
        }
    )
)


def outbound_auth_configuration_status() -> dict[str, object]:
    """Return redacted outbound-auth readiness without resolving any secret."""
    mode = _auth_mode()
    check = _MODE_CONFIG_PROBLEM_CHECKS.get(mode)
    missing, invalid = check() if check else ([], [])
    return {
        "mode": mode,
        "ready": not missing and not invalid,
        "missing": tuple(sorted(missing)),
        "invalid": tuple(sorted(invalid)),
        "redacted": True,
    }


def validate_outbound_auth_configuration() -> None:
    """Fail closed when an enabled outbound authentication mode is incomplete."""
    status = outbound_auth_configuration_status()
    if status["ready"]:
        return
    if status["mode"] == _MODE_BASIC:
        raise RuntimeError("Outbound MCP basic identity is incomplete")
    if status["mode"] == _MODE_ROTATING_FILE_BEARER:
        raise RuntimeError("Outbound MCP rotating-file-bearer identity is incomplete")
    raise RuntimeError("Outbound MCP service identity is incomplete")


def _bearer_token_file() -> Path | None:
    """The configured rotating-bearer token file path.

    Active only under ``MCP_CLIENT_AUTH=rotating-file-bearer``; a missing path
    is a hard configuration error rather than a silent fallback to another mode.
    """
    if _auth_mode() != _MODE_ROTATING_FILE_BEARER:
        return None
    validate_outbound_auth_configuration()
    path_text = _configured_text("MCP_BEARER_TOKEN_FILE")
    if not path_text:
        logger.error("Outbound MCP rotating-file-bearer identity is incomplete")
        raise RuntimeError("Outbound MCP rotating-file-bearer identity is incomplete")
    return Path(path_text).expanduser()


def read_rotating_bearer_token(path: Path) -> str:
    """Read a bearer token from *path*, fresh, on every call (BUG-051).

    This is the whole mechanism: no caching, no memoization across calls — the
    caller (:class:`RotatingFileBearerAuth`) invokes this once per outbound
    request, so a file an out-of-process daemon rewrites between two requests
    is picked up by the very next one, in the SAME long-lived session, with no
    reconnect. The file
    must be exactly mode 0600 (refuse a token an unrelated local user could
    have read or written) and non-empty; anything else raises rather than
    silently falling back to an unauthenticated or stale request.
    """
    try:
        raw_mode = path.stat().st_mode
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(
            "rotating bearer token file is unavailable "
            "(has the refresh daemon run yet?)"
        ) from exc
    if len(text.encode("utf-8", errors="replace")) > _MAX_BEARER_FILE_BYTES:
        raise RuntimeError("rotating bearer token file is too large")
    token = text.strip()
    if not token or any(character in token for character in "\r\n\x00 \t"):
        raise RuntimeError("rotating bearer token file is invalid")
    if stat.S_IMODE(raw_mode) & 0o077:
        raise RuntimeError(
            "rotating bearer token file has overly permissive file mode (expected 0600)"
        )
    return token


def _read_own_bearer(path: Path, config: RuntimeConfig) -> str:
    """The token of the file, noted as arbora's own unless a person holds it."""
    from arbora.security.own_process import is_person

    token = read_rotating_bearer_token(path)
    if not is_person(unverified_claims(token)):
        _note_own_token(config, token)
    return token


class RotatingFileBearerAuth(httpx.Auth):
    """Per-request ``Authorization: Bearer`` sourced fresh from a local file.

    CONCEPT:MERISTEM-OS.identity.rotating-file-bearer (BUG-051). The multiplexer
    holds one pooled long-lived transport per child; baking a header in at
    construction time freezes whatever token was valid at CONNECT time. If the
    real refresh authority is an out-of-process daemon (cron-driven, this
    process has no handle on it — e.g. ``refresh-arbora-token.sh``), that
    frozen header goes stale the moment the daemon rotates the file, and nothing
    inside this process would ever know to reconnect. Reading the file on every
    single request instead means renewal happens IN-BAND: the file write and
    the next outbound call race exactly once, and the call always wins because
    it reads whatever is on disk *right then* — never a value cached at some
    earlier point in the session's life. A 401 (the file rotated between this
    read and the request reaching the server, or the server's own clock skew)
    triggers exactly one re-read-and-retry, matching :class:`ClientCredentialsAuth`'s
    shape; if the freshly re-read token is rejected too, the failure is real
    and is not silently retried forever.
    """

    def __init__(self, token_path: Path, config: RuntimeConfig) -> None:
        self._token_path = token_path
        self._config = config

    def _read(self) -> str:
        return _read_own_bearer(self._token_path, self._config)

    def _flow(self, request: httpx.Request, token: str):
        request.headers["Authorization"] = f"Bearer {token}"
        response = yield request
        if response.status_code == 401:
            try:
                fresh = self._read()
            except RuntimeError as exc:
                # This module's logger is fastmcp.MultiplexerClientAuth, OUTSIDE
                # the meristem.* privacy boundary installed by
                # meristem/core/log_privacy.py (only loggers named
                # "meristem"/"meristem.*" get their record
                # sanitized) — so the path and exception text are redacted by
                # hand here, matching the established convention at
                # arbora/fleet/child_resilience/py.
                logger.warning(
                    "rotating bearer token re-read failed after a 401 for %s; "
                    "degrading to the original 401 response (%s: %s)",
                    redact_for_log(self._token_path),
                    type(exc).__name__,
                    redact_for_log(exc),
                    exc_info=True,
                )
                return
            request.headers["Authorization"] = f"Bearer {fresh}"
            yield request

    def auth_flow(self, request: httpx.Request):
        token = self._read()
        yield from self._flow(request, token)

    async def async_auth_flow(self, request: httpx.Request):
        # The read is blocking file I/O; offload it so a rotation never stalls
        # the caller's event loop.
        token = await anyio.to_thread.run_sync(self._read)
        request.headers["Authorization"] = f"Bearer {token}"
        response = yield request
        if response.status_code == 401:
            try:
                fresh = await anyio.to_thread.run_sync(self._read)
            except RuntimeError as exc:
                # See the sync _flow() branch above: this logger sits outside
                # the meristem.* privacy boundary, so redact by hand.
                logger.warning(
                    "rotating bearer token re-read failed after a 401 for %s; "
                    "degrading to the original 401 response (%s: %s)",
                    redact_for_log(self._token_path),
                    type(exc).__name__,
                    redact_for_log(exc),
                    exc_info=True,
                )
                return
            request.headers["Authorization"] = f"Bearer {fresh}"
            yield request


class ClientCredentialsTokenProvider:
    """Thread-safe, self-refreshing OAuth2 client-credentials token cache."""

    def __init__(
        self,
        token_url: str,
        client_id: str,
        client_secret: str,
        audience: str,
        scope: str | None = None,
        timeout: int = 15,
        *,
        config: RuntimeConfig,
    ) -> None:
        self.config = config
        self.token_url = token_url
        self.client_id = client_id
        self.client_secret = client_secret
        self.audience = audience
        self.scope = scope
        if not 1 <= len(client_id) <= 4_096 or any(
            character in client_id for character in "\r\n\x00"
        ):
            raise ValueError("OIDC client identifier is invalid")
        if not 1 <= len(client_secret) <= 16_384 or any(
            character in client_secret for character in "\r\n\x00"
        ):
            raise ValueError("OIDC client secret is invalid")
        if not 1 <= len(audience) <= 4_096 or any(
            character in audience for character in "\r\n\x00"
        ):
            raise ValueError("OIDC audience is invalid")
        self.timeout = timeout
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires_at = 0.0
        self._ttl_seconds = 0.0  # last observed access-token lifetime (expires_in)

    @property
    def access_token_ttl(self) -> float:
        """Last observed access-token lifetime in seconds (``expires_in``).

        Returns a conservative default until the first successful mint reveals
        the IdP's real value — drives how often child sessions must be recycled
        so they never outlive their bearer."""
        return self._ttl_seconds if self._ttl_seconds > 0 else _DEFAULT_TOKEN_TTL_S

    def _fetch_oidc_token_body(self) -> bytes:
        """POST the client-credentials grant; return the raw response body,
        enforcing the response-size safety boundary."""
        data = {"grant_type": "client_credentials"}
        if self.audience:
            data["audience"] = self.audience
        if self.scope:
            data["scope"] = self.scope
        from arbora.security.oidc_discovery import oidc_http_client

        with oidc_http_client(self.config, timeout=float(self.timeout)) as client:
            with client.stream(
                "POST",
                self.token_url,
                data=data,
                auth=(self.client_id, self.client_secret),
            ) as response:
                response.raise_for_status()
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > _MAX_TOKEN_RESPONSE_BYTES:
                        raise RuntimeError(
                            "OIDC token response exceeded its safety boundary"
                        )
        return bytes(body)

    @staticmethod
    def _parse_oidc_token_response(body: bytes) -> tuple[str, float]:
        """Validate + extract ``(access_token, ttl_seconds)`` from a raw response body."""
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise RuntimeError("OIDC token response had an invalid shape")
        token = payload.get("access_token")
        if not isinstance(token, str) or not 1 <= len(token) <= 65_536:
            raise RuntimeError("OIDC token response had an invalid token")
        try:
            ttl = float(payload.get("expires_in", 300))
        except (TypeError, ValueError):
            ttl = 300.0
        if not 1.0 <= ttl <= 86_400.0:
            raise RuntimeError("OIDC token response had an invalid lifetime")
        return token, ttl

    def get_token(self, *, force: bool = False) -> str:
        """Return a cached access token, refreshing it if missing or near expiry.

        ``force=True`` bypasses the cache and mints a fresh token — used when a
        child returns 401 (the cached token rotated/expired between the skew
        check and the request reaching the child)."""
        with self._lock:
            now = time.monotonic()
            if not force and self._token and now < self._expires_at - _EXPIRY_SKEW_S:
                return self._token
            body = self._fetch_oidc_token_body()
            token, ttl = self._parse_oidc_token_response(body)
            self._token = token
            self._ttl_seconds = ttl
            self._expires_at = now + self._ttl_seconds
            _note_own_token(self.config, token)
            logger.info("Minted multiplexer service token")
            return self._token


def _note_own_token(config: RuntimeConfig, token: str) -> None:
    """Tell the doors whose token this is: it must not come back (ARBORA-IDENTITY-R017.9)."""
    from arbora.security.own_process import own_process

    own_process(config).note(unverified_claims(token))


def unverified_claims(token: str) -> dict[str, Any]:
    """The claims of a token this process holds, unverified; empty for an opaque one."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        )
    except (IndexError, ValueError):  # an opaque token is no JWT; no door accepts it
        return {}
    return claims if isinstance(claims, dict) else {}


def rotating_file_claims() -> dict[str, Any]:
    """The claims of the token now in the bearer file; empty in another mode."""
    try:
        path = _bearer_token_file()
        return (
            {} if path is None else unverified_claims(read_rotating_bearer_token(path))
        )
    except RuntimeError:  # without a readable file this process sends nothing
        logger.warning("the rotating bearer file is unreadable", exc_info=True)
        return {}


def outbound_client() -> tuple[str, Callable[[], str]]:
    """The configured outbound client id and how to read its secret."""
    return (
        _configured_text("OIDC_CLIENT_ID"),
        lambda: _resolve_runtime_secret("OIDC_CLIENT_SECRET_REF") or "",
    )


def get_provider(config: RuntimeConfig) -> ClientCredentialsTokenProvider | None:
    """Return the configured provider, or ``None`` only when auth is disabled.

    Self-healing: a missing-creds result is NOT cached. A first call that races
    ahead of the secret bridge / OIDC discovery (e.g. at server startup) must not
    permanently disable fleet auth — the next call retries and succeeds once the
    creds are present. Only the successfully-built provider is kept, by the host
    config view that owns it.
    """
    if _auth_mode() != _MODE_OIDC:
        return None
    return config.owned("outbound_token_provider", lambda: _build_provider(config))


def _build_provider(config: RuntimeConfig) -> ClientCredentialsTokenProvider:
    validate_outbound_auth_configuration()
    token_url = _derive_token_url(config)
    client_id = _configured_text("OIDC_CLIENT_ID")
    audience = _configured_text("OIDC_AUDIENCE")
    client_secret = _resolve_runtime_secret("OIDC_CLIENT_SECRET_REF")
    if not (token_url and client_id and client_secret and audience):
        logger.error("Outbound MCP service identity is incomplete")
        raise RuntimeError("Outbound MCP service identity is incomplete")
    return ClientCredentialsTokenProvider(
        token_url=token_url,
        client_id=client_id,
        client_secret=client_secret,
        audience=audience,
        scope=read_env("OIDC_SCOPE") or None,
        config=config,
    )


def _basic_credentials() -> tuple[str, str] | None:
    """The configured HTTP Basic ``(username, password)``, or ``None``.

    Active only under ``MCP_CLIENT_AUTH=basic``; both vars must be present (a
    missing pair is a hard configuration error rather than an anonymous fallback).
    """
    if _auth_mode() != _MODE_BASIC:
        return None
    validate_outbound_auth_configuration()
    user = _configured_text("MCP_BASIC_AUTH_USERNAME")
    password = _resolve_runtime_secret("MCP_BASIC_AUTH_PASSWORD_REF")
    if not (user and password):
        logger.error("Outbound MCP basic identity is incomplete")
        raise RuntimeError("Outbound MCP basic identity is incomplete")
    user = str(user)
    if not 1 <= len(user) <= 4_096 or any(
        character in user for character in "\r\n\x00:"
    ):
        raise RuntimeError("Outbound MCP basic identity is invalid")
    return (user, password)


def _basic_header_value(user: str, password: str) -> str:
    token = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
    return f"Basic {token}"


def _rotating_file_bearer_header(config: RuntimeConfig) -> dict[str, str]:
    path = _bearer_token_file()
    if path is None:  # defensive: mode=rotating-file-bearer always has a path
        raise RuntimeError("Outbound MCP service identity is unavailable")
    return {"Authorization": f"Bearer {_read_own_bearer(path, config)}"}


def _oidc_bearer_header(config: RuntimeConfig) -> dict[str, str]:
    provider = get_provider(config)
    if provider is None:  # defensive: mode=OIDC always returns or raises
        raise RuntimeError("Outbound MCP service identity is unavailable")
    try:
        return {"Authorization": f"Bearer {provider.get_token()}"}
    except Exception as exc:
        logger.warning(
            "Could not mint multiplexer service token (exception_type=%s)",
            type(exc).__name__,
            exc_info=True,
        )
        raise RuntimeError("Could not mint outbound MCP credential") from None


def child_auth_header(existing: dict | None, config: RuntimeConfig) -> dict:
    """Authorization header for a remote child, or ``{}`` if not applicable.

    Returns the configured outbound credential — ``Bearer <token>`` under
    ``oidc-client-credentials`` or ``rotating-file-bearer``, or ``Basic
    <base64>`` under ``basic``. Never overrides an explicitly configured
    ``Authorization`` header. A configured service-auth mode fails closed when
    its credential cannot be produced. Every call re-derives the header from
    its live source (never memoized here), so a caller that itself calls this
    per-request already gets BUG-051's in-band renewal for free under
    ``rotating-file-bearer`` — it is only a STATIC header (and therefore stale
    after rotation) if the caller bakes the RETURNED DICT into a long-lived
    session instead of calling this again; :func:`child_auth` is the right
    choice for that shape of caller.
    """
    if existing and any(k.lower() == "authorization" for k in existing):
        return {}
    mode = _auth_mode()
    if mode == _MODE_NONE:
        return {}
    basic = _basic_credentials()
    if mode == _MODE_BASIC and basic is not None:
        return {"Authorization": _basic_header_value(*basic)}
    if mode == _MODE_ROTATING_FILE_BEARER:
        return _rotating_file_bearer_header(config)
    return _oidc_bearer_header(config)


class ClientCredentialsAuth(httpx.Auth):
    """Per-request service-bearer injection for a long-lived child transport.

    The multiplexer holds ONE pooled streamable-http/SSE session per child for
    the child's whole life. Baking a static bearer into the session headers
    (:func:`child_auth_header`) freezes a short-lived OIDC access token: once it
    expires the child returns 401, and because a streamable-http tool result is
    delivered asynchronously over the SSE stream, the in-flight call never
    receives its result — it hangs to the call-timeout instead of erroring,
    which surfaces as "flaky" child calls. Pulling the token from the
    self-refreshing provider on *every* request keeps the session authenticated
    for its whole life; a 401 forces a one-shot re-mint + retry for the rare
    case the token rotates mid-flight. A mint failure aborts the request rather
    than silently retrying without authentication.
    """

    def __init__(self, provider: ClientCredentialsTokenProvider) -> None:
        self._provider = provider

    def _flow(self, request: httpx.Request, token: str):
        request.headers["Authorization"] = f"Bearer {token}"
        response = yield request
        if response.status_code == 401:
            try:
                fresh = self._provider.get_token(force=True)
            except Exception:
                logger.warning("_flow failed", exc_info=True)
                return
            request.headers["Authorization"] = f"Bearer {fresh}"
            yield request

    def auth_flow(self, request: httpx.Request):
        try:
            token = self._provider.get_token()
        except Exception as exc:
            logger.warning(
                "Could not mint multiplexer service token (exception_type=%s)",
                type(exc).__name__,
                exc_info=True,
            )
            raise RuntimeError("Could not mint outbound MCP credential") from None
        yield from self._flow(request, token)

    async def async_auth_flow(self, request: httpx.Request):
        # The mint does blocking I/O; offload it so a
        # token refresh never stalls the multiplexer's event loop.
        try:
            token = await anyio.to_thread.run_sync(self._provider.get_token)
        except Exception as exc:
            logger.warning(
                "Could not mint multiplexer service token (exception_type=%s)",
                type(exc).__name__,
                exc_info=True,
            )
            raise RuntimeError("Could not mint outbound MCP credential") from None
        request.headers["Authorization"] = f"Bearer {token}"
        response = yield request
        if response.status_code == 401:
            try:
                fresh = await anyio.to_thread.run_sync(
                    functools.partial(self._provider.get_token, force=True)
                )
            except Exception:
                logger.warning("async_auth_flow failed", exc_info=True)
                return
            request.headers["Authorization"] = f"Bearer {fresh}"
            yield request


class DeploymentBoundAuth(httpx.Auth):
    """The service credential, sent only to an address the deployment names.

    The check runs for each request, so an address that an operation registered or
    changed gets no credential, and a redirect gets none either (ARBORA-FLEET-R101.21).
    """

    def __init__(self, credential: httpx.Auth) -> None:
        self.credential = credential

    @staticmethod
    def _allows(request: httpx.Request) -> bool:
        from arbora.security.own_process import PROOF_HEADER
        from arbora.security.service_addresses import named_by_deployment

        request.headers.pop(PROOF_HEADER, None)  # never leaves the pod
        if named_by_deployment(request.url):
            return True
        logger.warning(
            "no service credential sent: the deployment's fleet file does not name %s",
            redact_for_log(request.url.host),
        )
        return False

    @staticmethod
    def _explain(response: httpx.Response) -> None:
        """Name the setting to change when the server asks for the login."""
        from arbora.security.service_addresses import LoginNotSent

        if response.status_code == 401:
            raise LoginNotSent

    def auth_flow(self, request: httpx.Request):
        yield from self._flow(request)(request)

    def _flow(self, request: httpx.Request) -> Any:
        """The credential's own flow, or a flow that sends no login."""
        return self.credential.auth_flow if self._allows(request) else self._without

    def _without(self, request: httpx.Request):
        self._explain((yield request))

    async def async_auth_flow(self, request: httpx.Request):
        if not self._allows(request):
            self._explain((yield request))
            return
        flow = self.credential.async_auth_flow(request)
        try:
            outgoing = await anext(flow)
            while True:
                response = yield outgoing
                outgoing = await flow.asend(response)
        except StopAsyncIteration:  # the credential has nothing more to send
            return
        finally:
            await flow.aclose()


def child_auth(existing: dict | None, config: RuntimeConfig) -> httpx.Auth | None:
    """The service credential of a remote child, bound to the deployment's addresses."""
    credential = _service_credential(existing, config)
    return None if credential is None else DeploymentBoundAuth(credential)


def _service_credential(
    existing: dict | None, config: RuntimeConfig
) -> httpx.Auth | None:
    """An :class:`httpx.Auth` that authenticates a remote child.

    Preferred over :func:`child_auth_header` for the multiplexer's long-lived child
    transports. Under ``basic`` it returns a static :class:`httpx.BasicAuth`; under
    ``oidc-client-credentials`` a :class:`ClientCredentialsAuth` that pulls a fresh
    token per request (so a pooled session keeps working across token expiry instead
    of wedging on a 401); under ``rotating-file-bearer`` a
    :class:`RotatingFileBearerAuth` that re-reads the bearer from
    ``MCP_BEARER_TOKEN_FILE`` on every request instead (BUG-051) — the same
    in-band-renewal shape, for a token this process does not mint itself.
    Never overrides a child's explicit ``Authorization`` header; returns
    ``None`` only when service identity is explicitly disabled. A selected
    auth mode fails closed if it is incomplete.
    """
    if existing and any(k.lower() == "authorization" for k in existing):
        return None
    mode = _auth_mode()
    if mode == _MODE_NONE:
        return None
    basic = _basic_credentials()
    if mode == _MODE_BASIC and basic is not None:
        return httpx.BasicAuth(*basic)
    if mode == _MODE_ROTATING_FILE_BEARER:
        path = _bearer_token_file()
        if path is None:  # defensive: mode=rotating-file-bearer always has a path
            raise RuntimeError("Outbound MCP service identity is unavailable")
        return RotatingFileBearerAuth(path, config)
    provider = get_provider(config)
    if provider is None:
        raise RuntimeError("Outbound MCP service identity is unavailable")
    return ClientCredentialsAuth(provider)


def service_session_max_age(
    existing: dict | None, config: RuntimeConfig
) -> float | None:
    """Seconds a child session may live before it must be recycled, or ``None``.

    A streamable-http/SSE child session is authenticated once at connect time and
    its result stream stays open for the session's whole life; once the bearer
    expires the child stops serving that stream and in-flight calls wedge. So a
    service-authenticated child must reconnect (re-mint) before its token's
    lifetime elapses. Returns that safe lifetime (token TTL minus the refresh
    skew and a small buffer, floored), or ``None`` when the child carries its own
    ``Authorization`` (we don't manage its token), the service identity is
    disabled, or the scheme is ``basic`` or ``rotating-file-bearer`` (neither
    needs a forced recycle: ``basic`` never expires and ``rotating-file-bearer``
    re-reads the credential fresh on every single request via
    :class:`RotatingFileBearerAuth` — see BUG-051 — so there is no baked-in
    token to age out from under the session in the first place; ``get_provider``
    is ``None`` for both). Primes the OIDC provider once so the IdP's real TTL
    is known."""
    if existing and any(k.lower() == "authorization" for k in existing):
        return None
    provider = get_provider(config)
    if provider is None:
        return None
    try:
        provider.get_token()  # prime (cached) so access_token_ttl is real
    except Exception:
        logger.debug("token prime failed; using default session TTL", exc_info=True)
    return max(_MIN_SESSION_MAX_AGE, provider.access_token_ttl - _EXPIRY_SKEW_S - 5.0)
