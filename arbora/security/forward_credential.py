"""One audience-bound credential per forwarded fleet call (ARBORA-IDENTITY-R032.1).

A downstream server that must know the caller gets a credential bound to that
server: the result of an RFC 8693 token exchange when the identity provider
supports it, otherwise an arbora-signed caller assertion. Neither names an
audience other than the target, neither lives longer than 60 seconds, and the
caller's own token is never forwarded.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from arbora.core.environment import read_env

MODES = ("token_exchange", "signed_assertion")
MAX_TTL_SECONDS = 60
ISSUER = "arbora"
_KEY_LOCK = threading.Lock()
_KEY: list[Any] = []


class ForwardRefused(PermissionError):
    """A forwarding refusal carrying its closed code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ForwardCredential:
    """A bearer for one target; the token never appears in a repr or a trace."""

    token: str = field(repr=False)
    audience: str
    expires_at: int
    mode: str


def forward_mode() -> str:
    """The configured mode; any other value refuses at start."""
    mode = str(read_env("ARBORA_FORWARD_CREDENTIAL_MODE") or "signed_assertion")
    if mode not in MODES:
        raise ForwardRefused("FORWARD_MODE_UNKNOWN")
    return mode


def forward_ttl_seconds() -> int:
    """The credential lifetime, never above the hard cap."""
    configured = int(
        read_env("ARBORA_FORWARD_CREDENTIAL_TTL_SECONDS") or MAX_TTL_SECONDS
    )
    return max(1, min(configured, MAX_TTL_SECONDS))


def process_signing_key() -> Any:
    """The process's own RSA key, made once; its public half verifies assertions."""
    from joserfc.jwk import RSAKey

    with _KEY_LOCK:
        if not _KEY:
            _KEY.append(RSAKey.generate_key(2048))
        return _KEY[0]


def public_jwks() -> dict[str, Any]:
    """The verification keys of the process-signed assertions."""
    return {"keys": [process_signing_key().as_dict(is_private=False)]}


def _signed(actor: Any, audience: str, ttl: int, key: Any, now: int) -> str:
    from joserfc import jwt

    claims = {
        "iss": ISSUER,
        "sub": actor.actor_id,
        "tenant": actor.tenant_id,
        "aud": audience,
        "iat": now,
        "exp": now + ttl,
        "jti": secrets.token_hex(16),
    }
    return jwt.encode({"alg": "RS256", "typ": "JWT"}, claims, key)


def _exchanged(exchange: Callable[[str], str] | None, audience: str) -> str:
    if exchange is None:
        raise ForwardRefused("FORWARD_EXCHANGE_REFUSED")
    try:
        token = exchange(audience)
    except (ValueError, RuntimeError, PermissionError) as exc:
        raise ForwardRefused("FORWARD_EXCHANGE_REFUSED") from exc
    if not isinstance(token, str) or not token:
        raise ForwardRefused("FORWARD_EXCHANGE_REFUSED")
    return token


def mint_forward_credential(
    actor: Any,
    audience: str,
    mode: str | None = None,
    *,
    exchange: Callable[[str], str] | None = None,
    key: Any = None,
    now: int | None = None,
) -> ForwardCredential:
    """One credential for ``audience``; refuses rather than fall back to the caller's token."""
    chosen = mode or forward_mode()
    if chosen not in MODES:
        raise ForwardRefused("FORWARD_MODE_UNKNOWN")
    if actor is None or not getattr(actor, "actor_id", ""):
        raise ForwardRefused("FORWARD_ACTOR_MISSING")
    if not isinstance(audience, str) or not audience.strip():
        raise ForwardRefused("FORWARD_AUDIENCE_MISSING")
    issued = int(time.time()) if now is None else now
    ttl = forward_ttl_seconds()
    if chosen == "token_exchange":
        token = _exchanged(exchange, audience)
    else:
        token = _signed(actor, audience, ttl, key or process_signing_key(), issued)
    return ForwardCredential(token, audience, issued + ttl, chosen)


def attach_forward_credential(
    client: Any, credential: ForwardCredential | None
) -> bool:
    """Set the credential as the bearer of ``client``'s HTTP transport.

    ``False`` when the transport carries no HTTP headers (a local stdio or
    in-memory server has no bearer to set).
    """
    transport = getattr(client, "transport", None)
    headers = getattr(transport, "headers", None)
    if credential is None or not isinstance(headers, dict):
        return False
    headers["Authorization"] = f"Bearer {credential.token}"
    return True


__all__ = [
    "ForwardCredential",
    "ForwardRefused",
    "attach_forward_credential",
    "forward_mode",
    "forward_ttl_seconds",
    "mint_forward_credential",
    "process_signing_key",
    "public_jwks",
]
