"""The variables that arbora and a library both declare, settled one by one (R010.10).

Arbora serves its own command line and settings with some names that the connector SDK
reads too. Each side declares what it does with the name, so the shapes differ. This table
says for each name why, and which type a value must have for both readers. A difference
that is not in the table is reported by name and fails the test of this table.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import NamedTuple

__all__ = ["CORRECTED_TYPES", "SETTLED", "Settled"]


class Settled(NamedTuple):
    """One settled name: the owners that declare it, the type to check, and the reason."""

    declared_by: tuple[str, ...]
    type: str
    reason: str


_BOTH = ("arbora", "scion-sdk")
_DEFAULT = "arbora names its own default, the SDK leaves the default to each server"
_TEXT = "arbora takes the text from the command line, the SDK reads it as this type"
_REFERENCE = "arbora's setting is plain text that holds a reference to a secret"


def _all(type_: str, reason: str, *names: str) -> dict[str, Settled]:
    return dict.fromkeys(names, Settled(_BOTH, type_, reason))


SETTLED: Mapping[str, Settled] = MappingProxyType(
    {
        **_all(
            "string",
            _DEFAULT,
            "AUTH_TYPE",
            "DELEGATED_SCOPES",
            "HOST",
            "MCP_FLEET_REGISTRATION",
            "REQUESTS_CA_BUNDLE",
            "SSL_CERT_DIR",
            "SSL_CERT_FILE",
            "TLS_PROFILES",
        ),
        **_all("bool", _DEFAULT, "ENABLE_DELEGATION", "MCP_STDIO_PROHIBITED"),
        **_all(
            "int",
            _DEFAULT,
            "PORT",
            "SOURCE_HTTP_MAX_REDIRECTS",
            "SOURCE_HTTP_MAX_RESPONSE_BYTES",
        ),
        **_all(
            "int",
            _TEXT,
            "MCP_FLEET_REGISTRATION_TTL_SECS",
            "MCP_LISTEN_BACKLOG",
            "MCP_MAX_CONNECTIONS",
            "MCP_MAX_REQUEST_BYTES",
        ),
        **_all("bool", _TEXT, "MCP_TLS_TERMINATED"),
        **_all(
            "secret_reference",
            _REFERENCE,
            "OIDC_CLIENT_SECRET_REF",
            "TLS_CA_BUNDLE_REF",
            "TLS_CLIENT_CERT_REF",
            "TLS_CLIENT_KEY_PASSWORD_REF",
            "TLS_CLIENT_KEY_REF",
            "TLS_PROFILES_REF",
            "TLS_PROFILE_REF",
            "TLS_PROXY_URL_REF",
        ),
        "TRANSPORT": Settled(
            _BOTH,
            "string",
            "the SDK declares a number, but both read the name of a transport",
        ),
    }
)

#: Names that only a library declares, and whose declared type is not the one it reads:
#: a list of hosts or names declared as yes or no, seconds with a fraction as a whole
#: number. Each entry goes when the library declares the type that it reads.
CORRECTED_TYPES: Mapping[str, str] = MappingProxyType(
    {
        "CONNECTOR_TRANSPORT_TIMEOUT_SECONDS": "float",
        "EMBEDDING_ALLOWED_PRIVATE_HOSTS": "string",
        "MCP_REQUEST_BODY_TIMEOUT_SECONDS": "float",
        "SCION_UPSTREAMS_CALL_TIMEOUT_S": "float",
        "SCION_UPSTREAMS_CIRCUIT_COOLDOWN_S": "float",
        "SCION_UPSTREAMS_CONNECT_TIMEOUT_S": "float",
        "SCION_UPSTREAMS_IDLE_TTL_S": "float",
        "SCION_UPSTREAMS_INHERIT_ENV": "string",
        "SCION_UPSTREAMS_LIST_CACHE_TTL_S": "float",
        "SCION_UPSTREAMS_PROBE_INTERVAL_S": "float",
        "SCION_UPSTREAMS_RESTART_WINDOW_S": "float",
        "SCION_UPSTREAMS_STOP_GRACE_S": "float",
    }
)
