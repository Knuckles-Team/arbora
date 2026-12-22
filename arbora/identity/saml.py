"""Typed model for the native SAML service provider (ARBORA-IDENTITY-R012).

Slice .1: the typed model, construction validation, and refusal tests only.
Slice .2.1: the typed parsed-assertion model and the pure audience, recipient
and validity-window checks, each refused with a typed reason. Signature
verification, sign-in wiring and the live IdP probe are later slices.
"""

from __future__ import annotations

import base64
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Protocol
from urllib.parse import urlencode
from xml.sax.saxutils import escape, quoteattr

from .engine import IdentityUnavailable


@dataclass(frozen=True, slots=True)
class SamlServiceProvider:
    """A configured SAML service-provider identity, bound to one IdP certificate."""

    entity_id: str
    acs_url: str
    idp_certificate_pem: str

    def __post_init__(self) -> None:
        if not isinstance(self.entity_id, str) or not self.entity_id:
            raise IdentityUnavailable("SAML service provider requires an entity id")
        if not isinstance(self.acs_url, str) or not self.acs_url.startswith(
            ("https://", "http://")
        ):
            raise IdentityUnavailable(
                "SAML service provider requires a valid assertion consumer service URL"
            )
        if (
            not isinstance(self.idp_certificate_pem, str)
            or "BEGIN CERTIFICATE" not in self.idp_certificate_pem
        ):
            raise IdentityUnavailable(
                "SAML service provider requires a configured IdP certificate"
            )


class SamlRefusalReason(StrEnum):
    """Why a parsed assertion was refused."""

    WRONG_AUDIENCE = "wrong_audience"
    WRONG_RECIPIENT = "wrong_recipient"
    NOT_YET_VALID = "not_yet_valid"
    EXPIRED = "expired"
    SIGNATURE_VERIFIER_ABSENT = "signature_verifier_absent"
    INVALID_SIGNATURE = "invalid_signature"
    REPLAYED = "replayed"
    NOT_REQUESTED = "not_requested"


class SamlAssertionRefused(IdentityUnavailable):
    """A parsed SAML assertion failed a validity check; carries the typed reason."""

    def __init__(self, reason: SamlRefusalReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ParsedSamlAssertion:
    """The already-parsed claims of one assertion (no XML handled here)."""

    assertion_id: str
    issuer: str
    subject: str
    audiences: tuple[str, ...]
    recipient: str
    not_before: datetime
    not_on_or_after: datetime
    #: The id of the request this assertion answers; empty when nobody asked for it.
    in_response_to: str = ""

    def __post_init__(self) -> None:
        for name in ("assertion_id", "issuer", "subject", "recipient"):
            _require_text(getattr(self, name), f"SAML assertion requires a {name}")
        if not self.audiences:
            raise IdentityUnavailable("SAML assertion requires an audience")
        for audience in self.audiences:
            _require_text(audience, "SAML assertion requires an audience")
        for name in ("not_before", "not_on_or_after"):
            _require_aware(getattr(self, name), name)
        if self.not_on_or_after <= self.not_before:
            raise IdentityUnavailable("SAML assertion validity window is empty")


def _require_text(value: object, message: str) -> None:
    if not isinstance(value, str) or not value:
        raise IdentityUnavailable(message)


def _require_aware(value: object, name: str) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise IdentityUnavailable(
            f"SAML assertion {name} must be a timezone-aware datetime"
        )


def authn_request_url(
    sso_url: str, *, entity_id: str, acs_url: str, request_id: str, now: datetime
) -> str:
    """The provider's address with one sign-in request (SAML 2.0 HTTP-Redirect binding)."""
    names = "urn:oasis:names:tc:SAML:2.0"
    fields = {
        "xmlns:samlp": f"{names}:protocol",
        "xmlns:saml": f"{names}:assertion",
        "ID": request_id,
        "Version": "2.0",
        "IssueInstant": now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "Destination": sso_url,
        "AssertionConsumerServiceURL": acs_url,
        "ProtocolBinding": f"{names}:bindings:HTTP-POST",
    }
    held = " ".join(f"{name}={quoteattr(value)}" for name, value in fields.items())
    text = (
        f"<samlp:AuthnRequest {held}>"
        f"<saml:Issuer>{escape(entity_id)}</saml:Issuer></samlp:AuthnRequest>"
    )
    packer = zlib.compressobj(wbits=-15)
    packed = base64.b64encode(packer.compress(text.encode()) + packer.flush())
    join = "&" if "?" in sso_url else "?"
    return f"{sso_url}{join}{urlencode({'SAMLRequest': packed.decode('ascii')})}"


def check_assertion_conditions(
    provider: SamlServiceProvider,
    assertion: ParsedSamlAssertion,
    now: datetime,
    clock_skew: timedelta = timedelta(0),
) -> None:
    """Refuse unless audience, recipient and validity window all match."""
    if now.tzinfo is None:
        raise IdentityUnavailable("SAML check time must be timezone-aware")
    if provider.entity_id not in assertion.audiences:
        raise SamlAssertionRefused(
            SamlRefusalReason.WRONG_AUDIENCE, "assertion audience is not this provider"
        )
    if assertion.recipient != provider.acs_url:
        raise SamlAssertionRefused(
            SamlRefusalReason.WRONG_RECIPIENT, "assertion recipient is not the ACS URL"
        )
    now_utc = now.astimezone(UTC)
    if now_utc + clock_skew < assertion.not_before:
        raise SamlAssertionRefused(
            SamlRefusalReason.NOT_YET_VALID, "assertion is not yet valid"
        )
    if now_utc - clock_skew >= assertion.not_on_or_after:
        raise SamlAssertionRefused(SamlRefusalReason.EXPIRED, "assertion has expired")


class SamlSignatureVerifier(Protocol):
    """Injected port that verifies an assertion signature (crypto lives elsewhere)."""

    def verify(self, assertion: ParsedSamlAssertion, idp_certificate_pem: str) -> bool:
        """Return True only if the assertion is validly signed by the IdP certificate."""
        ...


def verify_assertion(
    provider: SamlServiceProvider,
    assertion: ParsedSamlAssertion,
    verifier: SamlSignatureVerifier | None,
    now: datetime,
    clock_skew: timedelta = timedelta(0),
) -> None:
    """Refuse without a verifier or on a bad signature, then check conditions."""
    if verifier is None:
        raise SamlAssertionRefused(
            SamlRefusalReason.SIGNATURE_VERIFIER_ABSENT,
            "no SAML signature verifier is configured",
        )
    if verifier.verify(assertion, provider.idp_certificate_pem) is not True:
        raise SamlAssertionRefused(
            SamlRefusalReason.INVALID_SIGNATURE, "assertion signature is invalid"
        )
    check_assertion_conditions(provider, assertion, now, clock_skew)


class SamlReplayStore(Protocol):
    """Injected port remembering which assertion IDs were already accepted."""

    async def register(self, assertion_id: str, expires_at: datetime) -> bool:
        """Record the ID; return True if it was new, False if already seen."""
        ...


async def check_assertion_replay(
    assertion: ParsedSamlAssertion, store: SamlReplayStore | None
) -> None:
    """Refuse an assertion whose ID was already accepted (call after verification)."""
    if store is None:
        raise IdentityUnavailable("no SAML replay store is configured")
    if (
        await store.register(assertion.assertion_id, assertion.not_on_or_after)
        is not True
    ):
        raise SamlAssertionRefused(
            SamlRefusalReason.REPLAYED, "assertion ID was already used"
        )
