"""The identity of one connector at the redemption of an approval (ARBORA-IDENTITY-R017.10).

A connector proves who it is with a short-lived token of its own workload. The token
opens one route and nothing else: no session, no actor and no scope comes from it. The
entries that name the connectors are a file of the deployment. No operation writes them.
"""

from __future__ import annotations

import hashlib
import json
import logging
import ssl
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from arbora.core.environment import read_env
from arbora.core.settings import RuntimeConfig
from arbora.security.key_cache import JwksCache
from arbora.security.own_process import OwnCredentialRefused, refuse_own_credential

__all__ = [
    "CONNECTOR_IDENTITIES_FILE",
    "ConnectorEntry",
    "ConnectorIdentities",
    "ConnectorIdentityRefused",
    "ConnectorIssuer",
    "connector_identities",
]

CONNECTOR_IDENTITIES_FILE = "ARBORA_CONNECTOR_IDENTITIES_FILE"
MAX_TOKEN_LIFETIME_SECONDS = 600
_ALGORITHMS = ("RS256",)
_MAX_FILE_BYTES = 1024 * 1024
_MAX_TOKEN_BYTES = 16_384
_JWKS_MAX_BYTES = 256 * 1024

logger = logging.getLogger(__name__)


class ConnectorIdentityRefused(PermissionError):
    """The presented token names no connector; ``code`` is the served refusal."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ConnectorIssuer(_Closed):
    """One issuer whose tokens name connectors, and only connectors."""

    issuer: str = Field(min_length=1, max_length=512)
    jwks_uri: str = Field(pattern=r"^https://[^\s@#]+$", max_length=512)
    audience: str = Field(min_length=1, max_length=256)
    #: The credential arbora presents to read the keys, when the issuer asks for one.
    jwks_token_file: str = ""
    ca_file: str = ""


class ConnectorEntry(_Closed):
    """Binds one token subject to one deployed connector of one tenant."""

    issuer: str = Field(min_length=1, max_length=512)
    subject: str = Field(min_length=1, max_length=512)
    tenant: str = Field(min_length=1, max_length=256)
    connector: str = Field(min_length=1, max_length=128)
    package: str = Field(min_length=1, max_length=256)
    url: str = ""
    command: str = ""
    args: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _one_endpoint(self) -> ConnectorEntry:
        if bool(self.url) == bool(self.command) or (self.args and not self.command):
            raise ValueError("a connector entry names one url or one command")
        return self

    @property
    def digest(self) -> str:
        """Changes with any field, so a changed entry voids what was bound to it."""
        text = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()

    def matches(self, registration: Any) -> bool:
        """Whether the live ``registration`` is still the deployed connector."""
        if registration is None:
            return False
        live = (
            registration.name,
            registration.kind,
            registration.desired,
            registration.package,
            str(registration.url or "").rstrip("/"),
            registration.command,
            tuple(registration.args),
        )
        return live == (
            self.connector,
            "connector",
            "enabled",
            self.package,
            self.url.rstrip("/"),
            self.command,
            self.args,
        )


class _File(_Closed):
    issuers: tuple[ConnectorIssuer, ...]
    connectors: tuple[ConnectorEntry, ...]

    @model_validator(mode="after")
    def _unambiguous(self) -> _File:
        issuers = [item.issuer for item in self.issuers]
        subjects = [(item.issuer, item.subject) for item in self.connectors]
        names = [(item.tenant, item.connector) for item in self.connectors]
        for values in (issuers, subjects, names):
            if len(set(values)) != len(values):
                raise ValueError("connector identities name one thing twice")
        if not {item.issuer for item in self.connectors} <= set(issuers):
            raise ValueError("a connector entry names an unknown issuer")
        return self


class ConnectorIdentities:
    """The deployed connector entries and the keys that prove them."""

    def __init__(
        self,
        issuers: tuple[ConnectorIssuer, ...],
        connectors: tuple[ConnectorEntry, ...],
        config: RuntimeConfig,
    ) -> None:
        checked = _File(issuers=issuers, connectors=connectors)
        self._issuers = {item.issuer: item for item in checked.issuers}
        self._by_subject = {
            (item.issuer, item.subject): item for item in checked.connectors
        }
        self._by_name = {
            (item.tenant, item.connector): item for item in checked.connectors
        }
        #: Its own cache: these keys never verify a caller of another door.
        self._keys = JwksCache(config)

    def entry(self, tenant: str, connector: str) -> ConnectorEntry | None:
        """The deployed entry of ``connector``, or ``None`` when it has no identity."""
        return self._by_name.get((tenant, connector))

    async def verify(self, token: str) -> ConnectorEntry:
        """The connector that presents ``token``.

        Raises:
            ConnectorIdentityRefused: ``UNAUTHENTICATED`` for a token that names no
                connector, ``UNAVAILABLE`` while the keys cannot be read.
        """
        issuer = self._issuers.get(_unverified_issuer(token))
        if issuer is None:
            raise ConnectorIdentityRefused("UNAUTHENTICATED")
        claims = _verified_claims(token, await self._fetched(issuer), issuer)
        _refuse_own(self._keys.config, claims, token)
        found = self._by_subject.get((issuer.issuer, str(claims.get("sub") or "")))
        if found is None:
            raise ConnectorIdentityRefused("UNAUTHENTICATED")
        return found

    async def _fetched(self, issuer: ConnectorIssuer) -> dict[str, Any]:
        import time

        now = time.monotonic()
        cached = self._keys.get(issuer.jwks_uri, now)
        if cached is not None:
            return cached
        from arbora.security.auth import _checked_jwks

        try:
            document = _checked_jwks(await _download(issuer))
        except Exception as exc:
            logger.warning(
                "the keys of a connector issuer are unreadable (%s)",
                type(exc).__name__,
                exc_info=True,
            )
            raise ConnectorIdentityRefused("UNAVAILABLE") from None
        self._keys.put(issuer.jwks_uri, document, now)
        return document


def _refuse_own(config: RuntimeConfig, claims: Mapping[str, Any], token: str) -> None:
    """A connector never is arbora itself, whatever the deployment declares."""
    try:
        refuse_own_credential(config, claims, token)
    except OwnCredentialRefused:
        raise ConnectorIdentityRefused("UNAUTHENTICATED") from None


def _unverified_issuer(token: str) -> str:
    """The issuer a token claims; it only selects a configured issuer's keys."""
    import base64

    if not token or len(token.encode("utf-8", "replace")) > _MAX_TOKEN_BYTES:
        return ""
    try:
        payload = token.split(".")[1]
        claims = json.loads(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        )
    except (IndexError, ValueError):
        return ""
    issuer = claims.get("iss") if isinstance(claims, dict) else None
    return issuer if isinstance(issuer, str) else ""


def _verified_claims(
    token: str, keys: dict[str, Any], issuer: ConnectorIssuer
) -> Mapping[str, Any]:
    from arbora.security.auth import TokenValidationError, _decode_jwt

    try:
        claims = _decode_jwt(
            token,
            keys,
            issuer=issuer.issuer,
            audience=issuer.audience,
            algorithms=list(_ALGORITHMS),
        )
    except TokenValidationError:
        raise ConnectorIdentityRefused("UNAUTHENTICATED") from None
    if claims.get("aud") not in (issuer.audience, [issuer.audience]):
        raise ConnectorIdentityRefused("UNAUTHENTICATED")
    if not _short_lived(claims):
        raise ConnectorIdentityRefused("UNAUTHENTICATED")
    return claims


def _short_lived(claims: Mapping[str, Any]) -> bool:
    issued, expires = claims.get("iat"), claims.get("exp")
    if type(issued) is not int or type(expires) is not int:
        return False
    return 0 < expires - issued <= MAX_TOKEN_LIFETIME_SECONDS


async def _download(issuer: ConnectorIssuer) -> Any:
    """Read the keys from the configured address only; no redirect is followed."""
    from arbora.core.transport import create_async_http_client

    headers = {}
    if issuer.jwks_token_file:
        token = Path(issuer.jwks_token_file).read_text(encoding="ascii").strip()
        headers["Authorization"] = f"Bearer {token}"
    trust = ssl.create_default_context(cafile=issuer.ca_file or None)
    async with create_async_http_client(
        timeout=10, verify=trust, headers=headers, follow_redirects=False
    ) as client:
        body = bytearray()
        async with client.stream("GET", issuer.jwks_uri) as response:
            if response.status_code != 200:
                raise RuntimeError("the issuer did not serve its keys")
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > _JWKS_MAX_BYTES:
                    raise RuntimeError("the key document is too large")
    return json.loads(body)


def connector_identities(config: RuntimeConfig) -> ConnectorIdentities | None:
    """The identities the deployment declares, or ``None`` when it declares none.

    A declared file that cannot be read or is ambiguous refuses the start.
    """
    path = str(read_env(CONNECTOR_IDENTITIES_FILE) or "").strip()
    if not path:
        return None
    raw = Path(path).read_bytes()
    if len(raw) > _MAX_FILE_BYTES:
        raise ValueError("the connector identities file is too large")
    declared = _File.model_validate_json(raw)
    return ConnectorIdentities(declared.issuers, declared.connectors, config)
