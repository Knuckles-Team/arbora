"""The operation API's own RFC 9728 protected-resource metadata (ARBORA-IDENTITY-R030.3.1).

The door publishes what the operation API protects and which authorization
servers admit it, so a client reads the issuer from the door instead of a
hand-entered setting. The inputs are the same the MCP endpoint's metadata uses
(``arbora/mcp_server/backing/server_auth.py::_wrap_with_resource_metadata``):
the configured issuer values and the native sign-in scopes. The document is
public, carries ``Cache-Control: max-age=300`` and holds no tenant or principal
data. With no public base URL configured the route answers ``404`` with the
``NOT_FOUND`` envelope and the ``401`` challenge stays the bare ``Bearer`` of
RFC 6750.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from secrets import token_hex
from typing import Any

from fastapi.responses import JSONResponse
from pydantic import BaseModel

from arbora.core.environment import read_env

#: The well-known path of the operation API resource (RFC 9728 section 3).
RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource/api/v1"

#: The setting the MCP server's public base URL defaults to (server_parser).
PUBLIC_BASE_URL_SETTING = "MCP_PUBLIC_BASE_URL"

#: The cache lifetime of the public document.
MAX_AGE_S = 300


class ProtectedResourceMetadata(BaseModel):
    """The closed RFC 9728 document; no tenant or principal data."""

    resource: str
    authorization_servers: list[str]
    scopes_supported: list[str]
    bearer_methods_supported: list[str]


def _policy_base_url(value: str) -> str:
    """The base URL under the auth URL policy, or ``""`` when it fails it.

    The policy mirrors ``server_auth::_secure_auth_url``: http or https, a
    hostname, no userinfo or fragment, and http only on loopback. A value that
    fails the policy counts as none: an invalid base is never advertised, and
    the ``404`` refusal answers it like an unset base.
    """
    from urllib.parse import urlsplit

    if len(value) > 8_192:
        return ""
    parsed = urlsplit(value)
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        return ""
    if parsed.scheme.lower() == "http" and parsed.hostname.lower() not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        return ""
    return value


def public_base_url() -> str:
    """The configured public base URL; empty when none is configured."""
    return _policy_base_url(str(read_env(PUBLIC_BASE_URL_SETTING, "") or "").strip())


def issuer_values(config: Any) -> list[str]:
    """The configured issuer values, the same the MCP metadata advertises."""
    raw = str(
        getattr(config, "auth_jwt_issuer", None)
        or read_env("AUTH_JWT_ISSUER", "")
        or ""
    )
    return [value.strip() for value in raw.split(",") if value.strip()]


def metadata_document(
    *, base_url: str, issuers: list[str]
) -> ProtectedResourceMetadata | None:
    """The document for a base URL, or ``None`` when none is configured."""
    if not base_url:
        return None
    from arbora.identity.ports import native_signin_scopes

    return ProtectedResourceMetadata(
        resource=f"{base_url}/api/v1",
        authorization_servers=list(issuers),
        scopes_supported=list(native_signin_scopes()),
        bearer_methods_supported=["header"],
    )


def challenge_url(base_url: str) -> str | None:
    """The URL a ``401`` challenge names; ``None`` when none is configured."""
    return f"{base_url}{RESOURCE_METADATA_PATH}" if base_url else None


def protected_resource_metadata_route(*, config: Any, registry_digest: str) -> Any:
    """The starlette route the served root app answers the document on."""
    from starlette.routing import Route

    return Route(
        RESOURCE_METADATA_PATH,
        protected_resource_metadata_handler(
            config=config, registry_digest=registry_digest
        ),
        methods=["GET"],
    )


def protected_resource_metadata_handler(
    *, config: Any, registry_digest: str
) -> Callable[[Any], Awaitable[JSONResponse]]:
    """The GET handler: the document, or the ``NOT_FOUND`` refusal."""
    from arbora.api.errors import ArboraErrorCode, ArboraRefusal, to_envelope

    async def route(_request: Any) -> JSONResponse:
        document = metadata_document(
            base_url=public_base_url(), issuers=issuer_values(config)
        )
        if document is None:
            status, envelope = to_envelope(
                ArboraRefusal(ArboraErrorCode.NOT_FOUND),
                op="api.resource_metadata",
                request_id=token_hex(12),
                registry_digest=registry_digest,
            )
            return JSONResponse(
                envelope,
                status_code=status,
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(
            document.model_dump(),
            headers={"Cache-Control": f"max-age={MAX_AGE_S}"},
        )

    route.__name__ = "protected_resource_metadata"
    return route
