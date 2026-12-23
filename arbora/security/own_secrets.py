"""The secrets that belong to arbora itself (ARBORA-FLEET-R101.25).

A declaration of a fleet server can name a secret reference. arbora's own client
secret, the engine secret and the keys that arbora signs or seals with are never the
answer to such a reference, whatever the deployment's fleet file says. The check looks
at the name and at the value, so another spelling or an alias changes nothing.
"""

from __future__ import annotations

import hmac
from collections.abc import Iterator, Mapping
from typing import Any

from arbora.core.environment import read_reference

__all__ = ["OWN_REFERENCES", "OWN_SECRETS", "is_own_value", "names_own_secret"]

#: Settings that hold a secret of arbora itself.
OWN_SECRETS = frozenset(
    {
        "ARBORA_MCP_TASK_CHANNEL_SECRET",
        "ARBORA_PLAN_SEAL_KEY_HEX",
        "ARBORA_TOKEN",
        "ARBORA_TOKEN_SECRET",
        "ARD_SIGNING_PRIVATE_KEY",
        "GRAPH_SERVICE_AUTH_SECRET",
        "MEDULLA_SIGNER_KEYS_JSON",
        "VAULT_SECRET_ID",
        "VAULT_TOKEN",
        "WEBUI_OIDC_CLIENT_SECRET",
        "WEBUI_SESSION_KEY",
    }
)
#: Settings that hold the reference of a secret of arbora itself.
OWN_REFERENCES = frozenset(
    {
        "ARBORA_CLIENT_REGISTRATION_TOKEN_REF",
        "FASTMCP_SERVER_AUTH_JWT_SECRET_REF",
        "FASTMCP_SERVER_AUTH_STATIC_TOKENS_REF",
        "IDENTITY_BROKER_CLIENT_SECRET_REF",
        "KEYCLOAK_CLIENT_SECRET_REF",
        "KG_AUTH_TOKEN_REF",
        "LANGFUSE_PERSISTENCE_HMAC_KEY_REF",
        "MCP_BASIC_AUTH_PASSWORD_REF",
        "MEMENTO_RAW_ENCRYPTION_KEY_REF",
        "OAUTH_UPSTREAM_CLIENT_SECRET_REF",
        "OIDC_CLIENT_SECRET_REF",
        "OPENAPI_CLIENT_SECRET_REF",
        "OPENAPI_PASSWORD_REF",
        "PERMISSIONS_SIGNING_KEY_REF",
        "TLS_CLIENT_KEY_PASSWORD_REF",
        "TLS_CLIENT_KEY_REF",
    }
)
_ENV = "env://"


def _references(config: Any) -> Iterator[str]:
    """The configured references of arbora's own secrets."""
    from arbora.security.settings import security_settings

    process: Mapping[str, Any] = security_settings(config).kg_identity_oauth2 or {}
    yield str(process.get("client_secret_ref") or process.get("client_secret") or "")
    for name in OWN_REFERENCES:
        yield str(config.declared_value(name) or "").strip()


def names_own_secret(reference: str, config: Any) -> bool:
    """Whether ``reference`` names a secret of arbora itself, directly or by alias."""
    alias = reference.removeprefix(_ENV)
    if reference.startswith(_ENV) and alias in OWN_SECRETS:
        return True
    mapped = (getattr(config, "mcp_fleet_secret_refs", None) or {}).get(alias)
    asked = {reference, str(mapped or reference)}
    return not asked.isdisjoint(filter(None, _references(config)))


def _values(config: Any) -> Iterator[str]:
    from scion_sdk.credentials.runtime_references import (
        resolve_runtime_secret_reference,
    )

    for name in OWN_SECRETS:
        yield str(read_reference(name, None) or "")
    for reference in filter(None, _references(config)):
        yield str(resolve_runtime_secret_reference(reference) or "")


def is_own_value(value: str, config: Any) -> bool:
    """Whether ``value`` equals a secret of arbora itself.

    An own secret that cannot be read raises: no answer is not a "no".
    """
    given = value.encode()
    return any(
        hmac.compare_digest(given, own.encode()) for own in _values(config) if own
    )
