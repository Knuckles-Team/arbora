"""Stateless bearer verification (ARBORA-IDENTITY-R017.3 to R017.7, R029.4).

``verify_bearer`` checks one local-issuer bearer in the one order of the spec:
signature, issuer, audience, expiry, not-before, then the required tenant claim.
It holds no state and never fills a missing tenant from a header, cookie or process
identity. The engine authority resolution that follows
(``request_identity.verify_local_bearer_token`` and the engine session) stays
mandatory: this module only proves the token itself.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from functools import partial
from typing import Any

from arbora.core.settings import RuntimeConfig
from arbora.security.key_cache import JwksCache

__all__ = [
    "BEARER_CLOCK_SKEW_SECONDS",
    "BearerRefusal",
    "BearerRefused",
    "BearerVerificationProfile",
    "VerifiedBearer",
    "bearer_evidence",
    "precheck_bearer",
    "profile_from_settings",
    "require_token_life",
    "verify_bearer",
]

#: Fixed clock skew allowed on ``exp`` and ``nbf``.
BEARER_CLOCK_SKEW_SECONDS = 30
_MAX_TOKEN_BYTES = 16_384
_ACCESS_TOKEN_MAX_SECONDS = 300
#: How long a person's access token may live, in minutes; 90 when unset, 120 at most.
PERSON_TOKEN_SETTING = "ARBORA_PERSON_TOKEN_MINUTES"
#: The same for a service that signs in as itself, never for a token that acts for a person.
SERVICE_TOKEN_SETTING = "ARBORA_SERVICE_TOKEN_MINUTES"
PERSON_TOKEN_MAX_MINUTES = 120
_PERSON_TOKEN_MINUTES = "90"
_SERVICE_TOKEN_MINUTES = "5"


class BearerRefusal(StrEnum):
    """Why a bearer was refused; the first ten answer 401, the last 503."""

    MISSING = "BEARER_MISSING"
    DUPLICATE_HEADER = "BEARER_DUPLICATE_HEADER"
    SIGNATURE_INVALID = "BEARER_SIGNATURE_INVALID"
    ISSUER_UNKNOWN = "BEARER_ISSUER_UNKNOWN"
    AUDIENCE_MISMATCH = "BEARER_AUDIENCE_MISMATCH"
    TENANT_MISSING = "BEARER_TENANT_MISSING"
    EXPIRED = "BEARER_EXPIRED"
    TOO_LONG_LIVED = "BEARER_TOO_LONG_LIVED"
    NOT_YET_VALID = "BEARER_NOT_YET_VALID"
    REVOKED = "BEARER_REVOKED"
    TENANT_MISMATCH = "TENANT_MISMATCH"
    AUTHORITY_UNAVAILABLE = "AUTHORITY_UNAVAILABLE"

    @property
    def status_code(self) -> int:
        return 503 if self is BearerRefusal.AUTHORITY_UNAVAILABLE else 401


class BearerRefused(PermissionError):
    """A bearer refusal; its public body is uniform for every 401 code."""

    def __init__(self, refusal: BearerRefusal, sentence: str = "") -> None:
        super().__init__(refusal.value)
        self.refusal = refusal
        #: What the holder of a verified token may be told; empty otherwise.
        self.sentence = sentence

    @property
    def status_code(self) -> int:
        return self.refusal.status_code

    @property
    def code(self) -> str:
        """The wire code; only the holder of a verified token learns a reason."""
        long = self.refusal is BearerRefusal.TOO_LONG_LIVED
        return "TOKEN_TOO_LONG_LIVED" if long else "UNAUTHENTICATED"

    @property
    def public_body(self) -> dict[str, str]:
        """One body for every 401, so the code is never an oracle; 503 names itself."""
        if self.status_code == 503:
            return {"error": BearerRefusal.AUTHORITY_UNAVAILABLE.value}
        return {"error": "unauthenticated"}


def _require_lifetime(seconds: Any, longest: int) -> None:
    if type(seconds) is not int or not 1 <= seconds <= longest:
        raise ValueError("BEARER_PROFILE_INVALID")


@dataclass(frozen=True, slots=True)
class BearerVerificationProfile:
    """What a deployment accepts as a bearer (``identity.bearer`` in config)."""

    issuer: str
    audience: str
    key_authority: str
    tenant_claim: str = "tenant_id"
    algorithms: tuple[str, ...] = ("RS256",)
    max_lifetime_seconds: int = _ACCESS_TOKEN_MAX_SECONDS
    #: For a person's token, at every door. ``None`` where no directory is asked at each
    #: request whether the person may still come in: such a token gets no longer life.
    person_lifetime_seconds: int | None = None
    #: For the token of a service itself. Arbora does not ask about a service at each
    #: request, so its token counts until it ends; only the operator allows a longer life.
    service_lifetime_seconds: int = _ACCESS_TOKEN_MAX_SECONDS
    #: The clients that only sign people in; their tokens may lack a person's claims.
    person_clients: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        text = (self.issuer, self.audience, self.key_authority, self.tenant_claim)
        if any(not isinstance(item, str) or not item.strip() for item in text):
            raise ValueError("BEARER_PROFILE_INVALID")
        if tuple(self.algorithms) != ("RS256",):
            raise ValueError("BEARER_PROFILE_INVALID")
        _require_lifetime(self.max_lifetime_seconds, _ACCESS_TOKEN_MAX_SECONDS)
        longest = PERSON_TOKEN_MAX_MINUTES * 60
        _require_lifetime(self.service_lifetime_seconds, longest)
        if self.person_lifetime_seconds is not None:
            _require_lifetime(self.person_lifetime_seconds, longest)

    @property
    def profile_id(self) -> str:
        return hashlib.sha256(
            json.dumps([self.issuer, self.audience, self.key_authority]).encode()
        ).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class VerifiedBearer:
    """A bearer whose token checks passed; it still lacks engine authority."""

    subject: str
    tenant: str
    client: str
    scopes: tuple[str, ...]
    expires_at: int
    evidence: Mapping[str, str] = field(default_factory=dict)
    #: The opaque session reference of ``MEDULLA-IDENTITY-R708`` (R029.4); never token text.
    session_ref: str | None = None
    #: The provider's ``webui:`` roles. They choose pages of the web interface and are no
    #: right in arbora.
    page_roles: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.subject.strip() or not self.tenant.strip():
            raise ValueError("BEARER_TENANT_MISSING")


def _page_roles(claims: Mapping[str, Any]) -> tuple[str, ...]:
    from arbora.security.provider_claims import provider_roles

    return tuple(role for role in provider_roles(claims) if role.startswith("webui:"))


def person_token_seconds() -> int:
    """The configured life of a person's access token; a wrong value refuses the start."""
    return _minutes_of(PERSON_TOKEN_SETTING, _PERSON_TOKEN_MINUTES)


def service_token_seconds() -> int:
    """The configured life of a service's own access token; 5 minutes when unset."""
    return _minutes_of(SERVICE_TOKEN_SETTING, _SERVICE_TOKEN_MINUTES)


def _minutes_of(setting: str, default: str) -> int:
    from arbora.core.environment import read_env

    stated = str(read_env(setting) or "").strip() or default
    if stated.isdecimal() and 5 <= int(stated) <= PERSON_TOKEN_MAX_MINUTES:
        return int(stated) * 60
    raise ValueError(
        f"{setting} must be a whole number of minutes from 5 to "
        f"{PERSON_TOKEN_MAX_MINUTES}"
    )


def _allowed_life(
    claims: Mapping[str, Any], profile: BearerVerificationProfile
) -> tuple[int, str]:
    """How many seconds this kind of token may live, and the setting that changes it."""
    from arbora.security.people import shows_a_person
    from arbora.security.proposer import is_service

    if shows_a_person(claims, profile.person_clients):
        if profile.person_lifetime_seconds is not None:
            return profile.person_lifetime_seconds, PERSON_TOKEN_SETTING
    elif is_service(claims):
        return profile.service_lifetime_seconds, SERVICE_TOKEN_SETTING
    return profile.max_lifetime_seconds, ""


def _check_lifetime(
    claims: Mapping[str, Any],
    issued: int,
    expires: int,
    profile: BearerVerificationProfile,
) -> None:
    limit, setting = _allowed_life(claims, profile)
    lives = expires - issued
    if lives <= limit + BEARER_CLOCK_SKEW_SECONDS:
        return
    sentence = (
        f"This access token lives {lives // 60} minutes; {limit // 60} are allowed. "
        "Shorten the lifetime of access tokens at the identity provider"
    )
    if setting:
        sentence += f" or raise {setting} (at most {PERSON_TOKEN_MAX_MINUTES})"
    logging.getLogger(__name__).warning("bearer refused: %s", sentence)
    raise BearerRefused(BearerRefusal.TOO_LONG_LIVED, f"{sentence}.")


def require_token_life(claims: Mapping[str, Any], runtime: RuntimeConfig) -> None:
    """Refuse a verified token that lives longer than its holder's kind of token may.

    Raises:
        BearerRefused: it lives too long, or does not say when it was issued.
    """
    profile = profile_from_settings(runtime)
    if profile is None:
        return
    issued, expires = claims.get("iat"), claims.get("exp")
    if type(issued) is not int or type(expires) is not int:
        raise BearerRefused(BearerRefusal.NOT_YET_VALID)
    _check_lifetime(claims, issued, expires, profile)


def _tenant(claims: Mapping[str, Any], name: str) -> str:
    """The stated tenant, or the one that the installation's rules give."""
    from arbora.security.tenant_rules import TenantRefused, tenant_for

    stated = {k: v for k, v in claims.items() if v is not None}
    try:
        return _claim(stated.get(name)) or _claim(tenant_for(stated))
    except TenantRefused:
        return ""


def _claim(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def verify_bearer(
    token: str,
    profile: BearerVerificationProfile,
    now: float,
    *,
    keys: Mapping[str, Any] | None,
    revoked: Callable[[Mapping[str, Any]], bool] = lambda _claims: False,
    expected_tenant: str | None = None,
) -> VerifiedBearer:
    """Verify one bearer in order; raise :class:`BearerRefused` with the first failure.

    ``keys`` is the JWKS of the profile's key authority (``None`` when it could not be
    read: ``AUTHORITY_UNAVAILABLE``). ``revoked`` is the engine's revocation answer for
    the decoded claims. ``expected_tenant`` is the tenant the request was addressed to;
    a different signed tenant refuses ``TENANT_MISMATCH``.
    """
    if not isinstance(token, str) or not token:
        raise BearerRefused(BearerRefusal.MISSING)
    if keys is None:
        raise BearerRefused(BearerRefusal.AUTHORITY_UNAVAILABLE)
    claims = _decode(token, keys, profile)
    if claims.get("iss") != profile.issuer:
        raise BearerRefused(BearerRefusal.ISSUER_UNKNOWN)
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    if profile.audience not in audiences:
        raise BearerRefused(BearerRefusal.AUDIENCE_MISMATCH)
    skew = BEARER_CLOCK_SKEW_SECONDS
    expires = claims.get("exp")
    if type(expires) is not int or expires + skew <= now:
        raise BearerRefused(BearerRefusal.EXPIRED)
    not_before = claims.get("nbf", claims.get("iat"))
    if type(not_before) is int and not_before - skew > now:
        raise BearerRefused(BearerRefusal.NOT_YET_VALID)
    issued = claims.get("iat")
    if type(issued) is not int or issued > now + skew:
        raise BearerRefused(BearerRefusal.NOT_YET_VALID)
    _check_lifetime(claims, issued, expires, profile)
    tenant = _tenant(claims, profile.tenant_claim)
    if not tenant:
        raise BearerRefused(BearerRefusal.TENANT_MISSING)
    if expected_tenant is not None and tenant != expected_tenant:
        raise BearerRefused(BearerRefusal.TENANT_MISMATCH)
    if revoked(claims):
        raise BearerRefused(BearerRefusal.REVOKED)
    scopes = claims.get("scopes", claims.get("scope", ()))
    if isinstance(scopes, str):
        scopes = scopes.split()
    session_ref = _claim(claims.get("session_ref")) or None
    return VerifiedBearer(
        subject=_claim(claims.get("sub")),
        tenant=tenant,
        client=_claim(claims.get("client_id", claims.get("azp"))),
        scopes=tuple(sorted(str(scope) for scope in scopes or ())),
        expires_at=expires,
        session_ref=session_ref,
        page_roles=_page_roles(claims),
        evidence={
            "source": "bearer",
            "issuer_profile": profile.profile_id,
            "key_id": _claim(claims.get("_kid")),
        },
    )


def _decode(
    token: str, keys: Mapping[str, Any], profile: BearerVerificationProfile
) -> dict[str, Any]:
    """Signature check only: claims are judged by the caller in the spec's order."""
    from joserfc import jwt
    from joserfc.errors import JoseError
    from joserfc.jwk import KeySet, KeySetSerialization

    if len(token.encode("utf-8", "ignore")) > _MAX_TOKEN_BYTES:
        raise BearerRefused(BearerRefusal.SIGNATURE_INVALID)
    try:
        key_set = KeySet.import_key_set(KeySetSerialization(keys=keys["keys"]))
        decoded = jwt.decode(token, key_set, algorithms=list(profile.algorithms))
    except (JoseError, ValueError, TypeError, KeyError):
        raise BearerRefused(BearerRefusal.SIGNATURE_INVALID) from None
    claims = dict(decoded.claims)
    claims["_kid"] = str(decoded.header.get("kid") or "")
    return claims


def bearer_evidence(
    *,
    request_id: str,
    outcome: VerifiedBearer | BearerRefused,
    profile: BearerVerificationProfile,
    policy_revision: str = "",
    principal: str = "",
    tenant: str = "",
    client: str = "",
) -> dict[str, str]:
    """The audit event of one bearer decision; it never holds token text."""
    event = {
        "source": "bearer",
        "request_id": request_id,
        "issuer_profile": profile.profile_id,
        "policy_revision": policy_revision,
    }
    if isinstance(outcome, VerifiedBearer):
        event.update(
            principal=outcome.subject,
            tenant=outcome.tenant,
            client=outcome.client,
            key_id=str(outcome.evidence.get("key_id", "")),
            result_status="verified",
        )
    else:
        event.update(
            principal=principal,
            tenant=tenant,
            client=client,
            refusal_code=outcome.refusal.value,
            result_status="refused",
        )
    return event


def _longer_life(runtime: RuntimeConfig) -> int | None:
    """A person's token life, where each request asks whether they may still come in."""
    from arbora.security.people import directory_people

    return person_token_seconds() if directory_people(runtime).bound else None


def profile_from_settings(runtime: RuntimeConfig) -> BearerVerificationProfile | None:
    """The deployment's bearer profile, or ``None`` when no local issuer is configured."""
    from arbora.security.provider_claims import sign_in_clients
    from arbora.security.settings import security_settings

    config = security_settings(runtime)
    issuer = str(config.auth_jwt_issuer or "").strip()
    audience = str(config.auth_jwt_audience or "").strip()
    authority = str(config.auth_jwt_jwks_uri or "").strip()
    if not (issuer and audience and authority):
        return None
    return BearerVerificationProfile(
        issuer=issuer,
        audience=audience,
        key_authority=authority,
        person_lifetime_seconds=_longer_life(runtime),
        service_lifetime_seconds=service_token_seconds(),
        person_clients=sign_in_clients(),
    )


async def precheck_bearer(
    token: str,
    *,
    key_cache: JwksCache,
    emit: Callable[[Mapping[str, str]], None] | None = None,
    request_id: str = "",
    fetch_keys: Callable[[str], Any] | None = None,
    now: float | None = None,
) -> VerifiedBearer | None:
    """Run :func:`verify_bearer` ahead of the engine authority resolution.

    Both ingress paths call this before ``verify_local_bearer_token``. It answers
    ``None`` only when the deployment configures no local issuer (the engine
    resolution then refuses as before); an unreadable key authority refuses
    ``AUTHORITY_UNAVAILABLE`` and a decoded-claims helper never admits a bearer.
    """
    import time as _time

    profile = profile_from_settings(key_cache.config)
    if profile is None:
        return None
    keys: Mapping[str, Any] | None
    try:
        if fetch_keys is None:
            from arbora.security.auth import fetch_jwks

            fetch_keys = partial(fetch_jwks, key_cache)
        keys = await fetch_keys(profile.key_authority)
    except Exception:
        logging.getLogger(__name__).debug(
            "an unreadable authority admits nothing", exc_info=True
        )
        keys = None
    try:
        verified = verify_bearer(
            token, profile, _time.time() if now is None else now, keys=keys
        )
    except BearerRefused as refused:
        if emit is not None:
            emit(
                bearer_evidence(request_id=request_id, outcome=refused, profile=profile)
            )
        raise
    if emit is not None:
        emit(bearer_evidence(request_id=request_id, outcome=verified, profile=profile))
    return verified
