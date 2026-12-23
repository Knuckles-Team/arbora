"""What the setup can check about arbora's own clients at the provider (ARBORA-IDENTITY-R056).

The setup fetches the two tokens that arbora fetches later as well, and says in words what
the provider still has to be told: an audience, a tenant or a right that is missing. The doors
verify every token again; this only turns a later 401 into a sentence. A person's token does
not exist yet at this point, so nothing is said about it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.security.bearer import (
    PERSON_TOKEN_MAX_MINUTES,
    PERSON_TOKEN_SETTING,
    SERVICE_TOKEN_SETTING,
)

from .cli import CommandRefused
from .own_keys import KeyStore, own_key_store, published_keys

__all__ = [
    "check_keys_apart",
    "check_own_clients",
    "check_provider",
    "check_web_client",
    "client_faults",
    "token_life_advice",
]

_BROKER_RIGHT = "identity:authenticate"


def client_faults(
    claims: Mapping[str, Any], *, issuer: str, audience: str, broker: bool
) -> list[str]:
    """What a client's access token lacks; names settings and claims, never a value of it."""
    from arbora.security.tenant_rules import TenantRefused, tenant_for

    if not claims:
        return ["its access token is not a signed token (JWT); choose that form"]
    faults = []
    if claims.get("iss") != issuer:
        faults.append("the token's iss is not AUTH_JWT_ISSUER")
    faults += _audience_faults(claims.get("aud"), audience, broker)
    try:
        tenant = tenant_for(claims)
    except TenantRefused:
        tenant = ""
    if not tenant:
        faults.append(
            "the token names no tenant; add the claim tenant_id at the provider, or set "
            "ARBORA_TENANT_RULES"
        )
    if broker and _rights(claims) != {_BROKER_RIGHT}:
        faults.append(f"the token must carry the right {_BROKER_RIGHT} and no other")
    return faults


def _audience_faults(stated: Any, audience: str, broker: bool) -> list[str]:
    if audience not in (stated if isinstance(stated, list) else [stated]):
        return [
            f"the token has no audience {audience!r}; add it to this client's access "
            "tokens at the provider, or correct AUTH_JWT_AUDIENCE"
        ]
    if broker and stated not in (audience, [audience]):
        return [f"the token must have the audience {audience!r} alone"]
    return []


def _rights(claims: Mapping[str, Any]) -> set[str]:
    from arbora.security.identity import base_capabilities, normalize_identity

    try:
        return set(base_capabilities(normalize_identity(claims)))
    except ValueError:  # a token without a subject carries no right
        return set()


def _way_out(setting: str, minutes: int) -> str:
    if minutes <= PERSON_TOKEN_MAX_MINUTES:
        return f"set {setting}={minutes}"
    return (
        f"shorten them there and set {setting}, at most to {PERSON_TOKEN_MAX_MINUTES}"
    )


def _life_of(claims: Mapping[str, Any]) -> int:
    """How many seconds a token lives; 0 when it does not say."""
    end, begin = claims.get("exp"), claims.get("iat")
    if type(end) is not int or type(begin) is not int:
        return 0
    return end - begin


def _when(needed: bool, text: str) -> tuple[str, ...]:
    return (text,) if needed else ()


def token_life_advice(
    claims: Mapping[str, Any], people_s: int, services_s: int
) -> tuple[str, ...]:
    """What to set when the provider's tokens live longer than arbora accepts.

    ``claims`` are those of arbora's own token, which is a real token of a service. No token
    of a person exists yet. A provider mostly gives all of them one life, so for people this
    is a good hint and no proof.
    """
    lives = _life_of(claims)
    minutes = -(-lives // 60)
    people = (
        f"The provider's access tokens live {minutes} minutes, and arbora accepts "
        f"{people_s // 60} from people. If the tokens of the client for people live as "
        f"long, nobody can sign in: {_way_out(PERSON_TOKEN_SETTING, minutes)}."
    )
    services = (
        f"The provider's access tokens for services live {minutes} minutes, and arbora "
        f"accepts {services_s // 60}. A service that calls arbora is refused: "
        f"{_way_out(SERVICE_TOKEN_SETTING, minutes)}. A longer life has a price: a service "
        "that you disable at the provider stays in until its token ends."
    )
    return _when(lives > people_s, people) + _when(lives > services_s, services)


def check_own_clients(config: Any) -> tuple[str, ...]:
    """Refuse the setup with every fault of the two clients at once; else give advice."""
    from arbora.security.bearer import person_token_seconds, service_token_seconds
    from arbora.security.client_credentials import unverified_claims
    from arbora.security.request_identity import acquire_process_identity_token
    from arbora.security.settings import security_settings

    from .broker_token import broker_token

    settings = security_settings(config)
    expected = {
        "issuer": str(settings.auth_jwt_issuer or ""),
        "audience": str(settings.auth_jwt_audience or ""),
    }
    broker = broker_token(config)
    if broker is None:
        raise CommandRefused("IDENTITY_BROKER_REQUIRED", "IDENTITY_BROKER_CLIENT_ID")
    held = {
        "arbora's own client": (acquire_process_identity_token(config), False),
        "the client of the identity broker": (broker.get(), True),
    }
    said = [
        f"{who}: {fault}"
        for who, (token, is_broker) in held.items()
        for fault in client_faults(
            unverified_claims(token), broker=is_broker, **expected
        )
    ]
    if said:
        raise CommandRefused("SETUP_CLIENT_INCOMPLETE", "; ".join(said))
    own = unverified_claims(held["arbora's own client"][0])
    return token_life_advice(own, person_token_seconds(), service_token_seconds())


async def check_keys_apart(
    fetch: Callable[[], Awaitable[Mapping[str, Any]]],
    store: Callable[[], KeyStore] = own_key_store,
) -> None:
    """Refuse the setup when arbora signs with a key of the provider.

    Whoever holds the provider's key can sign in as anybody. So arbora never holds one, and
    a store into which somebody copied it is not used.
    """
    published = {
        key.get("n") for key in (await fetch()).get("keys", ()) if key.get("n")
    }
    if any(key.get("n") in published for key in published_keys(store())["keys"]):
        raise CommandRefused(
            "SETUP_KEY_SHARED",
            "arbora's signing key is also a key of the sign-in provider. Run "
            "arbora-identity rotate --stolen, and replace the key at the provider",
        )


async def check_provider(
    config: Any, fetch: Callable[[], Awaitable[Mapping[str, Any]]]
) -> None:
    """What the setup asks the provider itself, before it writes anything."""
    await check_keys_apart(fetch)
    await check_web_client(config)


async def check_web_client(config: Any, transport: Any = None) -> None:
    """Refuse the setup when the provider plainly refuses the client for people."""
    from .fresh_flow import FRESH_CALLBACK, page_origin
    from .oidc_transport import HttpOidcTransport
    from .sign_in_checks import SignInMisconfigured
    from .web_client import people_issuer, redirect_address, web_client

    client = web_client()
    if not client or not config.enable_web_ui:
        return
    try:
        address = redirect_address(config)
        issuer = people_issuer(str(config.auth_jwt_issuer or ""))
    except SignInMisconfigured as missing:
        raise CommandRefused("SETUP_CLIENT_INCOMPLETE", str(missing)) from None
    asked = transport or HttpOidcTransport()
    fresh = page_origin(config) + FRESH_CALLBACK
    said = [
        wanted
        for wanted in (address, fresh)
        if await asked.refuses_client(issuer, client, wanted)
    ]
    if said:
        raise CommandRefused(
            "SETUP_CLIENT_INCOMPLETE",
            f"the provider refuses the client {client!r}; allow the redirect address "
            f"{' and '.join(said)} there, and check the client id",
        )
