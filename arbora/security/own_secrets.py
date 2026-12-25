"""The secrets that belong to arbora itself (ARBORA-FLEET-R101.25).

A declaration of a fleet server can name a secret reference. arbora's own client
secret, the engine secret and the keys that arbora signs or seals with are never the
answer to such a reference, whatever the deployment's fleet file says. The check looks
at the name and at the value, so another spelling or an alias changes nothing. The keys
that arbora made and keeps itself (``arbora.core.kept_keys``) are covered in both ways,
in the vault and in their files.
"""

from __future__ import annotations

import hmac
from collections.abc import Iterator, Mapping
from contextlib import suppress
from posixpath import normpath
from typing import Any
from urllib.parse import unquote

from arbora.core.environment import read_reference
from arbora.core.kept_keys import KEPT_KEYS, kept_key_folder
from arbora.security.named_secrets import OPERATOR, read_named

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


def _is_kept_key(reference: str) -> bool:
    """Whether the path of ``reference`` ends as the place of a key that arbora keeps.

    The field, the version and the mount before the path make no other key of it.
    """
    path = unquote(reference.partition("://")[2]).partition("#")[0].partition("?")[0]
    parts = normpath(f"/{path}").strip("/").split("/")
    files = [str(kept_key_folder() / key.rsplit("/", 1)[-1]) for key in KEPT_KEYS]
    places = [place.strip("/").split("/") for place in (*KEPT_KEYS, *files)]
    return any(parts[-len(place) :] == place for place in places)


def _kept_file(key: str) -> str:
    """The key as arbora keeps it in a file; empty when it was never made."""
    with suppress(FileNotFoundError):
        path = kept_key_folder() / key.rsplit("/", 1)[-1]
        return path.read_text(encoding="ascii").strip()
    return ""


def _kept_values() -> Iterator[str]:
    """The keys that arbora made; one that was never made holds nothing."""
    if str(read_reference("SECRETS_VAULT_URL", None) or "").strip():
        from arbora.security.secrets import create_secrets_client

        read = create_secrets_client().backend.get
        yield from (str(read(key) or "").strip() for key in KEPT_KEYS)
        return
    yield from map(_kept_file, KEPT_KEYS)


def _references(config: Any) -> Iterator[str]:
    """The configured references of arbora's own secrets."""
    from arbora.security.settings import security_settings

    process: Mapping[str, Any] = security_settings(config).kg_identity_oauth2 or {}
    yield str(process.get("client_secret_ref") or process.get("client_secret") or "")
    for name in OWN_REFERENCES:
        yield str(config.declared_value(name) or "").strip()


def _is_known(asked: set[str], config: Any) -> bool:
    """Whether one of the references is configured for arbora, or is a key it keeps."""
    known = not asked.isdisjoint(filter(None, _references(config)))
    return known or any(map(_is_kept_key, asked))


def names_own_secret(reference: str, config: Any) -> bool:
    """Whether ``reference`` names a secret of arbora itself, directly or by alias."""
    alias = reference.removeprefix(_ENV)
    if reference.startswith(_ENV) and alias in OWN_SECRETS:
        return True
    mapped = (getattr(config, "mcp_fleet_secret_refs", None) or {}).get(alias)
    asked = {reference, str(mapped or reference)}
    return _is_known(asked, config)


def _values(config: Any) -> Iterator[str]:
    from scion_sdk.credentials.runtime_references import (
        resolve_runtime_secret_reference,
    )

    for name in OWN_SECRETS:
        yield str(read_reference(name, None) or "")
    for reference in filter(None, _references(config)):
        yield str(
            read_named(reference, OPERATOR, resolve_runtime_secret_reference) or ""
        )
    yield from _kept_values()


def is_own_value(value: str, config: Any) -> bool:
    """Whether ``value`` equals a secret of arbora itself.

    An own secret that cannot be read raises: no answer is not a "no".
    """
    given = value.strip().encode()
    return any(
        hmac.compare_digest(given, own.strip().encode())
        for own in _values(config)
        if own.strip()
    )
