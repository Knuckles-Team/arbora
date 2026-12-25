"""Federated sign-in: the OIDC code flow and the SAML ACS (ARBORA-IDENTITY-R009.2.3, R012.2.3.2).

Arbora verifies the external identity and hands it to the engine's ``external_login``; the
engine's identity-provider mapping and JIT policy decide. Arbora evaluates no mapping rule.

Arbora holds nothing between the redirect and the callback. The state, nonce and PKCE
verifier are sealed in the engine by ``register_login_state`` and released exactly once by
``consume_login_state``; a SAML assertion id is recorded by ``register_assertion``, which
refuses a second use. Every refusal reaches the browser as the one 401; the precise code
goes to the audit event only, so no refusal tells an attacker which check failed.

PIN-LAG: the three ``token`` operations are engine ``main`` shapes the pinned release
lacks; until it carries them, the routes answer ``UNAVAILABLE`` naming the missing shape.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, Protocol
from urllib.parse import urlencode

from arbora.security.named_secrets import OPERATOR, read_named
from arbora.security.people import PeopleSlot

from .engine import IdentityUnavailable
from .mfa_ceremonies import Audit, log_audit
from .oidc import OidcRefusalReason, OidcTokenRefused, check_id_token_claims
from .oidc_transport import pkce_challenge
from .saml import (
    ParsedSamlAssertion,
    SamlAssertionRefused,
    SamlRefusalReason,
    SamlServiceProvider,
    authn_request_url,
    check_assertion_replay,
    verify_assertion,
)

OIDC_LOGIN, OIDC_CALLBACK, SAML_LOGIN, SAML_ACS = (
    "/auth/oidc/login",
    "/auth/oidc/callback",
    "/auth/saml/login",
    "/auth/saml/acs",
)
#: The engine refuses a longer life; the state and verifier live ten minutes at most.
LOGIN_STATE_TTL_MS = 600_000
HINT_COOKIE = "__Host-arbora_oidc_hint"
#: Begins the name of the cookie that marks the browser of one started sign-in.
SIGN_IN_COOKIE = "__Host-arbora_sign_in_"
#: The names of a fresh sign-in for one decision and of its proof (``fresh_flow``).
FRESH_STATE, FRESH_PROOF = ".fresh-", "fresh-proof-"
_SPENT = "IDENTITY_TOKEN_SPENT"
_REPLAY = "IDENTITY_REPLAY"
_SAML_CODES = MappingProxyType(
    {
        SamlRefusalReason.WRONG_AUDIENCE: "SAML_AUDIENCE_MISMATCH",
        SamlRefusalReason.WRONG_RECIPIENT: "SAML_AUDIENCE_MISMATCH",
        SamlRefusalReason.NOT_YET_VALID: "SAML_EXPIRED",
        SamlRefusalReason.EXPIRED: "SAML_EXPIRED",
        SamlRefusalReason.INVALID_SIGNATURE: "SAML_SIGNATURE_INVALID",
        SamlRefusalReason.REPLAYED: "SAML_REPLAYED",
        SamlRefusalReason.NOT_REQUESTED: "SAML_NOT_REQUESTED",
    }
)


class FederatedRefused(PermissionError):
    """A federated sign-in step refused; ``code`` is for the audit event, never the body."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class FederatedIdentity:
    """A verified external identity, ready for the engine's ``external_login``."""

    protocol: str
    idp_id: str
    subject: str
    claims: dict[str, list[str]]
    username_hint: str | None = None
    hint: str | None = None


@dataclass(frozen=True, slots=True)
class OidcProvider:
    """One ``identity.oidc.providers`` entry; the secret is a reference, never a value."""

    id: str
    issuer: str
    client_id: str
    secret_ref: str


@dataclass(frozen=True, slots=True)
class SamlProvider:
    """One ``identity.saml.providers`` entry; the certificate is a reference."""

    id: str
    entity_id: str
    acs_url: str
    idp_certificate_ref: str
    #: Where the provider takes the sign-in request.
    sso_url: str


@dataclass(frozen=True, slots=True)
class ReadSamlResponse:
    """What the injected reader found in a response, with no verification done."""

    assertion: ParsedSamlAssertion
    attributes: Mapping[str, tuple[str, ...]]
    signature_count: int
    signed_is_read_assertion: bool


class SamlResponseReader(Protocol):
    """XML and signature implementation (``arbora.identity.saml_reader``, R012.2.5)."""

    def read(self, response: str) -> ReadSamlResponse:
        """Parse the response; raise ``ValueError`` when it is not a SAML response."""
        ...

    def verify(self, assertion: ParsedSamlAssertion, idp_certificate_pem: str) -> bool:
        """True only when the read assertion is validly signed by the certificate."""
        ...


def _https(value: Any) -> str:
    if not isinstance(value, str) or not value.startswith("https://"):
        raise IdentityUnavailable("the provider's sign-in address must use https")
    return value


def _ident(value: Any) -> str:
    if not isinstance(value, str) or not value or "." in value:
        raise IdentityUnavailable("identity provider id is invalid")
    return value


def oidc_providers(text: str) -> dict[str, OidcProvider]:
    """Parse ``identity.oidc.providers`` (JSON text); refuse a malformed entry."""
    try:
        return {
            _ident(item["id"]): OidcProvider(
                item["id"],
                item["issuer"],
                item["client_id"],
                item["secret_ref"],
            )
            for item in json.loads(text or "[]")
        }
    except (ValueError, KeyError, TypeError, AttributeError):
        raise IdentityUnavailable("identity.oidc.providers is malformed") from None


def saml_providers(text: str) -> dict[str, SamlProvider]:
    """Parse ``identity.saml.providers`` (JSON text); refuse a malformed entry."""
    try:
        return {
            _ident(item["id"]): SamlProvider(
                item["id"],
                item["entity_id"],
                item["acs_url"],
                item["idp_certificate_ref"],
                _https(item["sso_url"]),
            )
            for item in json.loads(text or "[]")
        }
    except (ValueError, KeyError, TypeError, AttributeError):
        raise IdentityUnavailable("identity.saml.providers is malformed") from None


async def token_op(
    client: Any, graph: str, op: str, request: dict[str, Any], kind: str
) -> Any:
    """One engine ``token`` operation; an engine refusal is a ``FederatedRefused``."""
    from medulla import EngineResponseError
    from medulla.generated.security import decode_identity, send_identity

    try:
        async with asyncio.timeout(5):
            response = await send_identity(
                client,
                {"op": {"family": "token", "op": op, "request": request}},
                graph,
            )
            decode_identity(response)
    except EngineResponseError as refused:
        if refused.code in (_SPENT, _REPLAY):
            raise FederatedRefused(refused.code) from None
        logging.getLogger(__name__).warning(
            "the engine refused %s: %s", op, refused.code
        )
        raise IdentityUnavailable("qualified identity operation unavailable") from None
    except Exception:  # an unanswered question refuses nothing and admits nothing
        logging.getLogger(__name__).warning(
            "identity authority unavailable", exc_info=True
        )
        raise IdentityUnavailable("qualified identity operation unavailable") from None
    payload = response.payload
    if not isinstance(payload, dict) or payload.get("kind") != kind:
        raise IdentityUnavailable("identity response kind disagrees")
    return payload.get("value")


class EngineSamlReplayStore:
    """The ``SamlReplayStore`` port over the engine's ``register_assertion``."""

    def __init__(self, client: Any, graph: str, idp_id: str) -> None:
        self._client, self._graph, self._idp = client, graph, idp_id

    async def register(self, assertion_id: str, expires_at: datetime) -> bool:
        """True when the id was new; False when the engine already held it."""
        try:
            await token_op(
                self._client,
                self._graph,
                "register_assertion",
                {
                    "idp_id": self._idp,
                    "assertion_id": assertion_id,
                    "not_on_or_after_ms": int(expires_at.timestamp() * 1000),
                },
                "done",
            )
        except FederatedRefused as refused:
            if refused.code == _REPLAY:
                return False
            raise
        return True


@dataclass(frozen=True, slots=True)
class SignInStart:
    """Where to send the browser, and the cookie that keeps its secret until the answer."""

    url: str
    cookie: str
    browser: str


def is_fresh_state(state: str) -> bool:
    """Whether a state belongs to a fresh sign-in, which opens no session."""
    return FRESH_STATE in state or state.startswith(FRESH_PROOF)


def _start_cookie(state: str) -> str:
    """Each sign-in has its own cookie, so two of them in two tabs both end well."""
    return SIGN_IN_COOKIE + hashlib.sha256(state.encode()).hexdigest()[:16]


class BroughtStarts:
    """The started sign-ins of one browser, read from the cookies of its request."""

    def __init__(self, read: Callable[[str], str]) -> None:
        self._read = read
        #: The cookies this answer used up; they are deleted, after a refusal too.
        self.ended: list[str] = []

    def take(self, state: str) -> str:
        """The browser's secret for the sign-in ``state``, or an empty text."""
        name = _start_cookie(state)
        self.ended.append(name)
        return self._read(name)


def state_key(state: str, browser: str) -> str:
    """The name the engine keeps a login state under.

    The digest binds the whole state, the provider included, to the browser that started
    the sign-in. An answer that another browser brings finds no state. The engine also
    takes only the letters of URL-safe base64, and a state has a dot.
    """
    return hashlib.sha256(f"{state}\0{browser}".encode()).hexdigest()


def _slot(people: Any) -> Any:
    return people or PeopleSlot()


def _assertion_facts(read: ReadSamlResponse) -> dict[str, Any]:
    """The attributes of a verified assertion, and its issuer.

    An attribute that calls itself ``iss`` does not name the issuer.
    """
    facts: dict[str, Any] = {name: list(held) for name, held in read.attributes.items()}
    single = {name: held[0] for name, held in facts.items() if len(held) == 1}
    return {**facts, **single, "iss": read.assertion.issuer}


class Federation:
    """The OIDC and SAML sign-in steps over one engine client and one public origin."""

    def __init__(
        self,
        client: Any,
        graph: str,
        origin: str,
        *,
        tenant: str,
        oidc: Mapping[str, OidcProvider] | None = None,
        saml: Mapping[str, SamlProvider] | None = None,
        transport: Any = None,
        saml_reader: SamlResponseReader | None = None,
        resolve: Callable[[str], str | None] | None = None,
        clock: Callable[[], datetime] | None = None,
        audit: Audit = log_audit,
        people: Any = None,
    ) -> None:
        #: The host's directory of people: it holds back too many new people at once and
        #: records what a sign-in changed.
        self.people = _slot(people)
        self._client, self._graph, self._origin = client, graph, origin
        self._tenant = tenant
        self._oidc, self._saml = dict(oidc or {}), dict(saml or {})
        self._transport, self._reader = transport, saml_reader
        self._resolve = resolve or _resolve_secret
        self._clock = clock or (lambda: datetime.now(UTC))
        self._audit = audit

    @property
    def redirect_uri(self) -> str:
        return self._origin + OIDC_CALLBACK

    def audit(self, protocol: str, provider: str, outcome: str) -> None:
        """One audit event: protocol, provider and outcome; never a secret."""
        self._audit({"protocol": protocol, "provider": provider, "outcome": outcome})

    def _refuse(self, protocol: str, provider: str, code: str) -> FederatedRefused:
        self.audit(protocol, provider, code)
        return FederatedRefused(code)

    # -- OIDC ---------------------------------------------------------------

    async def _register(self, state: str, nonce: str, verifier: str) -> str:
        """Hold one sign-in in the engine; the new secret of the browser that starts it."""
        browser = secrets.token_urlsafe(32)
        await token_op(
            self._client,
            self._graph,
            "register_login_state",
            {
                "state": state_key(state, browser),
                "nonce": nonce,
                "pkce_verifier": verifier,
                "ttl_ms": LOGIN_STATE_TTL_MS,
            },
            "done",
        )
        return browser

    async def _spend(self, state: str, browser: str) -> dict[str, Any]:
        """The held sign-in, once and only for the browser that started it."""
        if not browser:
            raise FederatedRefused(_SPENT)
        return dict(
            await token_op(
                self._client,
                self._graph,
                "consume_login_state",
                {"state": state_key(state, browser)},
                "login_state",
            )
        )

    async def oidc_start(self, provider_id: str | None) -> SignInStart:
        """Seal state, nonce and verifier in the engine; the URL to send the browser to."""
        provider = self._oidc.get(provider_id or "")
        if provider is None:
            raise self._refuse("oidc", str(provider_id), "OIDC_PROVIDER_UNKNOWN")
        endpoint = await self._transport.authorization_endpoint(provider.issuer)
        state = f"{provider.id}.{secrets.token_urlsafe(24)}"
        nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        browser = await self._register(state, nonce, verifier)
        query = urlencode(
            {
                "response_type": "code",
                "client_id": provider.client_id,
                "redirect_uri": self.redirect_uri,
                "scope": "openid profile email",
                "state": state,
                "nonce": nonce,
                "code_challenge": pkce_challenge(verifier),
                "code_challenge_method": "S256",
            }
        )
        join = "&" if "?" in endpoint else "?"
        return SignInStart(f"{endpoint}{join}{query}", _start_cookie(state), browser)

    def _provider_of(self, state: str) -> OidcProvider | None:
        """The provider that a sign-in started at; a fresh sign-in is not one."""
        if is_fresh_state(state):
            return None
        return self._oidc.get(state.partition(".")[0])

    async def oidc_complete(
        self, query: Mapping[str, str], starts: BroughtStarts
    ) -> FederatedIdentity:
        """Consume the state, exchange the code, check the token; refuse uniformly."""
        state, code = query.get("state", ""), query.get("code", "")
        browser = starts.take(state)
        provider = self._provider_of(state)
        if provider is None or not code or "error" in query:
            raise self._refuse("oidc", state.partition(".")[0], "OIDC_STATE_MISMATCH")
        try:
            released = await self._spend(state, browser)
        except FederatedRefused:
            raise self._refuse("oidc", provider.id, "OIDC_STATE_MISMATCH") from None
        exchanged = await self._exchange(provider, code, released["pkce_verifier"])
        self._check_token(provider, exchanged.claims, released["nonce"])
        subject = exchanged.claims.get("sub")
        if not isinstance(subject, str) or not subject:
            raise self._refuse("oidc", provider.id, "OIDC_TOKEN_INVALID")
        claims = self._stated("oidc", provider.id, subject, exchanged.claims)
        hint = exchanged.claims.get("preferred_username")
        return FederatedIdentity(
            "oidc",
            provider.id,
            subject,
            claims,
            hint if isinstance(hint, str) else None,
            f"{provider.id}.{exchanged.id_token}",
        )

    def _stated(
        self, protocol: str, provider: str, subject: str, claims: Mapping[str, Any]
    ) -> dict[str, list[str]]:
        """What the engine's rules may read, for a person who may come in.

        A bearer token of the same provider passes the same selection and the same checks
        (``arbora.security.people``), so both ways of signing in give the same roles.
        """
        from arbora.security.people import PersonRefused, check_admitted
        from arbora.security.provider_claims import rule_claims

        try:
            check_admitted(subject, claims, self._tenant)
        except PersonRefused as refused:
            self.audit(protocol, provider, refused.code)
            raise
        return rule_claims(claims)

    async def _exchange(self, provider: OidcProvider, code: str, verifier: str) -> Any:
        secret = self._resolve(provider.secret_ref)
        if not secret:
            raise IdentityUnavailable("OIDC client secret is not available")
        try:
            return await self._transport.exchange(
                provider.issuer,
                client_id=provider.client_id,
                client_secret=secret,
                code=code,
                verifier=verifier,
                redirect_uri=self.redirect_uri,
            )
        except PermissionError:
            raise self._refuse("oidc", provider.id, "OIDC_TOKEN_INVALID") from None

    def _check_token(
        self, provider: OidcProvider, claims: Mapping[str, Any], nonce: str
    ) -> None:
        try:
            check_id_token_claims(
                claims,
                issuer=provider.issuer,
                audience=provider.client_id,
                nonce=nonce,
                now=self._clock(),
            )
        except OidcTokenRefused as refused:
            code = (
                "OIDC_NONCE_MISMATCH"
                if refused.reason is OidcRefusalReason.NONCE_MISMATCH
                else "OIDC_TOKEN_INVALID"
            )
            raise self._refuse("oidc", provider.id, code) from None

    async def end_session_url(self, hint: str | None) -> str | None:
        """The provider's logout URL carrying ``id_token_hint``, or ``None``."""
        provider = self._oidc.get((hint or "").partition(".")[0])
        if provider is None:
            return None
        try:
            endpoint = await self._transport.end_session_endpoint(provider.issuer)
        except Exception:
            logging.getLogger(__name__).debug(
                "logout never fails on a provider outage", exc_info=True
            )
            return None
        if endpoint is None:
            return None
        query = urlencode(
            {
                "id_token_hint": (hint or "").partition(".")[2],
                "post_logout_redirect_uri": self._origin + "/",
            }
        )
        return f"{endpoint}{'&' if '?' in endpoint else '?'}{query}"

    # -- SAML ---------------------------------------------------------------

    async def saml_start(self, provider_id: str | None) -> SignInStart:
        """Hold one request in the engine; the provider's address with that request."""
        provider = self._saml.get(provider_id or "")
        if provider is None:
            raise self._refuse("saml", str(provider_id), "SAML_PROVIDER_UNKNOWN")
        request_id = "_" + secrets.token_hex(20)
        state = f"{provider.id}.{request_id}"
        browser = await self._register(state, request_id, request_id)
        url = authn_request_url(
            provider.sso_url,
            entity_id=provider.entity_id,
            acs_url=provider.acs_url,
            request_id=request_id,
            now=self._clock(),
        )
        return SignInStart(url, _start_cookie(state), browser)

    async def saml_complete(
        self, form: Mapping[str, str], starts: BroughtStarts
    ) -> FederatedIdentity:
        """Signature, conditions, request, replay, in that order (R012.2.3.2)."""
        if self._reader is None:
            raise IdentityUnavailable("no SAML response reader is configured")
        try:
            read = self._reader.read(form.get("SAMLResponse", ""))
        except ValueError:
            raise self._refuse("saml", "", "SAML_UNSIGNED") from None
        assertion = read.assertion
        provider = next(
            (p for p in self._saml.values() if p.acs_url == assertion.recipient), None
        )
        if provider is None:
            raise self._refuse("saml", "", "SAML_AUDIENCE_MISMATCH")
        state = f"{provider.id}.{assertion.in_response_to}"
        browser = starts.take(state)
        self._check_signatures(provider, read)
        await self._verify_saml(provider, assertion, state, browser)
        stated = _assertion_facts(read)
        claims = self._stated("saml", provider.id, assertion.subject, stated)
        return FederatedIdentity("saml", provider.id, assertion.subject, claims)

    def _check_signatures(self, provider: SamlProvider, read: ReadSamlResponse) -> None:
        if read.signature_count == 0:
            raise self._refuse("saml", provider.id, "SAML_UNSIGNED")
        if read.signature_count > 1 or not read.signed_is_read_assertion:
            raise self._refuse("saml", provider.id, "SAML_SIGNATURE_WRAPPING")

    async def _verify_saml(
        self,
        provider: SamlProvider,
        assertion: ParsedSamlAssertion,
        state: str,
        browser: str,
    ) -> None:
        pem = self._resolve(provider.idp_certificate_ref)
        if not pem:
            raise IdentityUnavailable("SAML IdP certificate is not available")
        service = SamlServiceProvider(provider.entity_id, provider.acs_url, pem)
        try:
            verify_assertion(service, assertion, self._reader, self._clock())
            await self._check_requested(state, browser)
            await check_assertion_replay(
                assertion,
                EngineSamlReplayStore(self._client, self._graph, provider.id),
            )
        except SamlAssertionRefused as refused:
            code = _SAML_CODES.get(refused.reason, "SAML_SIGNATURE_INVALID")
            raise self._refuse("saml", provider.id, code) from None

    async def _check_requested(self, state: str, browser: str) -> None:
        """Refuse an assertion that does not answer this browser's own open request."""
        try:
            await self._spend(state, browser)
        except FederatedRefused:
            raise SamlAssertionRefused(
                SamlRefusalReason.NOT_REQUESTED, "this browser did not ask for it"
            ) from None


def _resolve_secret(ref: str) -> str | None:
    from arbora.security.secrets import create_secrets_client

    return read_named(ref, OPERATOR, create_secrets_client().resolve_ref)


def federation_from_settings(
    client: Any,
    graph: str,
    origin: str,
    *,
    tenant: str,
    people: Any = None,
    saml_reader: Any = None,
) -> Federation | None:
    """A ``Federation`` when providers are configured, else ``None`` (the routes are absent)."""
    from arbora.core.environment import read_env

    oidc = oidc_providers(str(read_env("ARBORA_IDENTITY_OIDC_PROVIDERS") or ""))
    saml = saml_providers(str(read_env("ARBORA_IDENTITY_SAML_PROVIDERS") or ""))
    if not oidc and not saml:
        return None
    from .oidc_transport import HttpOidcTransport

    return Federation(
        client,
        graph,
        origin,
        tenant=tenant,
        people=people,
        oidc=oidc,
        saml=saml,
        transport=HttpOidcTransport(),
        saml_reader=saml_reader or _entry_point_reader(),
    )


def _entry_point_reader() -> Any:
    """The SAML reader: an installed entry point of ``arbora.identity.saml_reader``, else the built-in."""
    from importlib.metadata import entry_points

    for point in entry_points(group="arbora.identity.saml_reader"):
        return point.load()()
    from .saml_reader import SamlReader

    return SamlReader()
