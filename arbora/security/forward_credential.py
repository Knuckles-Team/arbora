"""One audience-bound credential per forwarded fleet call (ARBORA-IDENTITY-R032.1).

A downstream server that must know the caller gets a credential bound to that
server: the result of an RFC 8693 token exchange when the identity provider
supports it, otherwise an arbora-signed caller assertion. Neither names an
audience other than the target, neither lives longer than 60 seconds, and the
caller's own token is never forwarded.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from arbora.core.environment import read_env

MODES = ("token_exchange", "signed_assertion")
#: The served well-known route that publishes the verification keys.
FORWARD_JWKS_PATH = "/.well-known/arbora-forward-jwks.json"
#: The public keys of the tokens that arbora issues to connectors for a person.
ISSUER_JWKS_PATH = "/.well-known/arbora-issuer-jwks.json"
#: The acting-party label the identity provider records for an exchange.
EXCHANGE_LABEL = "agent:fleet-forward"
MAX_TTL_SECONDS = 60
ISSUER = "arbora"


def _build_signing_key() -> Any:
    """One process-wide RSA signing key, built once at import (no lock, no race)."""
    from joserfc.jwk import RSAKey

    return RSAKey.generate_key(
        2048, parameters={"use": "sig", "alg": "RS256"}, auto_kid=True
    )


#: Built at import so the first credential pays no keygen and import leaves no
#: lock-guarded mutable state behind (ARBORA-HOST-R039.13). An RSAKey is immutable
#: for the process's life, so this is not run-time state.
_KEY: Any = _build_signing_key()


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
    return _KEY


def public_jwks() -> dict[str, Any]:
    """The verification keys of the process-signed assertions."""
    return {"keys": [process_signing_key().as_dict(is_private=False)]}


def _run_mark(actor: Any) -> dict[str, bool]:
    """The claim by which arbora knows a run that comes back with this credential."""
    from arbora.security.actor_context import SessionUse
    from arbora.security.own_process import RUN_CLAIM
    from arbora.security.run_tool_subset import inside_agent_run

    used_by = getattr(actor, "used_by", SessionUse.UNKNOWN)
    if inside_agent_run() or used_by is not SessionUse.REQUEST:
        return {RUN_CLAIM: True}
    return {}


def _signed(actor: Any, audience: str, ttl: int, key: Any, now: int) -> str:
    from joserfc import jwt

    claims: dict[str, Any] = {
        "iss": ISSUER,
        "sub": actor.actor_id,
        "tenant": actor.tenant_id,
        "aud": audience,
        "iat": now,
        "exp": now + ttl,
        "jti": secrets.token_hex(16),
        **_run_mark(actor),
    }
    header = {"alg": "RS256", "typ": "JWT", "kid": key.kid}
    return jwt.encode(header, claims, key)


def settings_exchange(audience: str, config: Any) -> str:
    """Exchange the caller's token for one bound to ``audience`` (RFC 8693).

    The endpoint and client are the declared settings; the exchange itself is
    ``exchange_token_for_agent``. A missing setting or caller token raises.
    ``config`` is the host's own view, handed in by host composition.
    """
    from arbora.security.client_credentials import exchange_client_settings
    from arbora.security.delegated_auth import exchange_token_for_agent

    declared = exchange_client_settings(config)
    if not all(declared.values()):
        raise RuntimeError("the token exchange endpoint or client is not declared")
    return exchange_token_for_agent(
        EXCHANGE_LABEL, config=declared, audience=audience, settings=config
    )


def _exchange_call(
    exchange: Callable[[str], str] | None, audience: str, config: Any
) -> str:
    if exchange is not None:
        return exchange(audience)
    if config is None:
        raise RuntimeError("no host configuration to exchange under")
    return settings_exchange(audience, config)


def _exchanged(
    exchange: Callable[[str], str] | None, audience: str, config: Any
) -> str:
    try:
        token = _exchange_call(exchange, audience, config)
    except (ValueError, RuntimeError, PermissionError) as exc:
        raise ForwardRefused("FORWARD_EXCHANGE_REFUSED") from exc
    if not isinstance(token, str) or not token:
        raise ForwardRefused("FORWARD_EXCHANGE_REFUSED")
    return token


def _require_foreign_audience(audience: Any, config: Any) -> None:
    if not isinstance(audience, str) or not audience.strip():
        raise ForwardRefused("FORWARD_AUDIENCE_MISSING")
    own = (getattr(config, f"{door}_jwt_audience", None) for door in ("auth", "mcp"))
    if audience in own:
        # Arbora would take the credential for the person's own request.
        raise ForwardRefused("FORWARD_EXCHANGE_REFUSED")


def mint_forward_credential(
    actor: Any,
    audience: str,
    mode: str | None = None,
    *,
    exchange: Callable[[str], str] | None = None,
    config: Any = None,
    key: Any = None,
    now: int | None = None,
) -> ForwardCredential:
    """One credential for ``audience``; refuses rather than fall back to the caller's token."""
    chosen = mode or forward_mode()
    if chosen not in MODES:
        raise ForwardRefused("FORWARD_MODE_UNKNOWN")
    if actor is None or not getattr(actor, "actor_id", ""):
        raise ForwardRefused("FORWARD_ACTOR_MISSING")
    _require_foreign_audience(audience, config)
    issued = int(time.time()) if now is None else now
    ttl = forward_ttl_seconds()
    if chosen == "token_exchange":
        token = _exchanged(exchange, audience, config)
    else:
        token = _signed(actor, audience, ttl, key or process_signing_key(), issued)
    return ForwardCredential(token, audience, issued + ttl, chosen)


def current_actor_or_none() -> Any:
    """The verified actor of this request, or ``None`` (the forward then refuses)."""
    from arbora.security.actor_context import IdentityRequiredError, current_actor

    try:
        return current_actor()
    except IdentityRequiredError:
        return None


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
    "FORWARD_JWKS_PATH",
    "ISSUER_JWKS_PATH",
    "attach_forward_credential",
    "current_actor_or_none",
    "forward_mode",
    "forward_ttl_seconds",
    "mint_forward_credential",
    "process_signing_key",
    "public_jwks",
    "settings_exchange",
]
