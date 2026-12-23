"""Security settings read through the host's configuration view at call time.

The security modules read their settings through :func:`security_settings`,
which takes the :class:`~arbora.core.settings.RuntimeConfig` of the host the
caller runs inside, so two hosts can hold different settings. Each field names
the setting it reads.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from arbora.core.settings import RuntimeConfig

__all__ = ["SecuritySettings", "empty_settings", "security_settings"]

#: Asymmetric JWT signature algorithms accepted when none are configured.
DEFAULT_JWT_ALGORITHMS: tuple[str, ...] = (
    "RS256",
    "RS384",
    "RS512",
    "PS256",
    "PS384",
    "PS512",
    "ES256",
    "ES384",
    "ES512",
    "EdDSA",
)


def _raw(config: RuntimeConfig, key: str) -> Any:
    """The value of ``key`` through the host's own configuration view."""
    value = config.declared_value(key)
    if isinstance(value, (list, dict)):
        return json.dumps(value)
    return value


def _text(config: RuntimeConfig, key: str) -> str | None:
    value = str(_raw(config, key) or "").strip()
    return value or None


def _list(config: RuntimeConfig, key: str) -> list[str]:
    raw = str(_raw(config, key) or "").strip()
    if not raw:
        return []
    if raw.startswith("["):
        parsed = json.loads(raw)
        return [str(item).strip() for item in parsed if str(item).strip()]
    return [item.strip() for item in raw.split(",") if item.strip()]


def _mapping(config: RuntimeConfig, key: str) -> Any:
    raw = str(_raw(config, key) or "").strip()
    return json.loads(raw) if raw else None


@dataclass(frozen=True)
class SecuritySettings:
    """One immutable snapshot of the security settings."""

    auth_jwt_jwks_uri: str | None = None  # AUTH_JWT_JWKS_URI
    auth_jwt_issuer: str | None = None  # AUTH_JWT_ISSUER
    auth_jwt_audience: str | None = None  # AUTH_JWT_AUDIENCE
    auth_jwt_algorithms: list[str] = field(
        default_factory=lambda: list(DEFAULT_JWT_ALGORITHMS)
    )  # AUTH_JWT_ALGORITHMS
    mcp_jwt_audience: str | None = None  # FASTMCP_SERVER_AUTH_JWT_AUDIENCE
    kg_policy_version: str | None = None  # KG_POLICY_VERSION
    kg_auth_token_ref: str | None = None  # KG_AUTH_TOKEN_REF
    kg_identity_oauth2: dict[str, Any] | None = None  # KG_IDENTITY_OAUTH2
    deployment_profile: str = "tiny"  # DEPLOYMENT_PROFILE
    graph_service_endpoints: list[str] | None = None  # GRAPH_SERVICE_ENDPOINTS
    identity_group_capability_map: dict[str, list[str]] | None = None
    engine_breaker_cooldown: float = 15.0  # ENGINE_BREAKER_COOLDOWN
    oidc_tls_profile: str | None = None  # OIDC_TLS_PROFILE
    oidc_tls_profile_ref: str | None = None  # OIDC_TLS_PROFILE_REF
    oidc_http_allowed_private_hosts: list[str] = field(default_factory=list)


def security_settings(config: RuntimeConfig) -> SecuritySettings:
    """Read the security settings through ``config``, the host's configuration view."""
    return SecuritySettings(
        auth_jwt_jwks_uri=_text(config, "AUTH_JWT_JWKS_URI"),
        auth_jwt_issuer=_text(config, "AUTH_JWT_ISSUER"),
        auth_jwt_audience=_text(config, "AUTH_JWT_AUDIENCE"),
        auth_jwt_algorithms=_list(config, "AUTH_JWT_ALGORITHMS")
        or list(DEFAULT_JWT_ALGORITHMS),
        mcp_jwt_audience=_text(config, "FASTMCP_SERVER_AUTH_JWT_AUDIENCE"),
        kg_policy_version=_text(config, "KG_POLICY_VERSION"),
        kg_auth_token_ref=_text(config, "KG_AUTH_TOKEN_REF"),
        kg_identity_oauth2=_mapping(config, "KG_IDENTITY_OAUTH2"),
        deployment_profile=_text(config, "DEPLOYMENT_PROFILE") or "tiny",
        graph_service_endpoints=_list(config, "GRAPH_SERVICE_ENDPOINTS") or None,
        identity_group_capability_map=_mapping(config, "IDENTITY_GROUP_CAPABILITY_MAP"),
        engine_breaker_cooldown=float(config.declared_value("ENGINE_BREAKER_COOLDOWN")),
        oidc_tls_profile=_text(config, "OIDC_TLS_PROFILE"),
        oidc_tls_profile_ref=_text(config, "OIDC_TLS_PROFILE_REF"),
        oidc_http_allowed_private_hosts=_list(
            config, "OIDC_HTTP_ALLOWED_PRIVATE_HOSTS"
        ),
    )


def empty_settings(config: Any, *names: str) -> list[str]:
    """Those of ``names`` for which ``config`` has no value."""
    return [n for n in names if not str(getattr(config, n, None) or "").strip()]
