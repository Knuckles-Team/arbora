"""What arbora checks about sign-in before it serves (ARBORA-IDENTITY-R056).

A person is the pair of a provider and its subject. Arbora therefore serves one provider,
and it refuses to start when the provider in its settings is not the one that the engine's
store was set up with: an equal subject would inherit another person's data.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

from arbora.core.settings import RuntimeConfig

__all__ = [
    "SETUP_COMMAND",
    "SignInMisconfigured",
    "check_registered_provider",
    "check_sign_in_settings",
    "signs_in_anybody",
    "who_may_enter",
]

logger = logging.getLogger(__name__)

SETUP_COMMAND = "arbora-identity setup"
_NOT_INITIALIZED = "IDENTITY_NOT_INITIALIZED"
#: Issuers where anybody can make an account. The list can not be complete, so the setup
#: always says who may enter (``who_may_enter``).
_ANYBODY = re.compile(
    r"https://(accounts\.google\.com|appleid\.apple\.com|gitlab\.com"
    r"|www\.linkedin\.com(/oauth)?|(www|limited)\.facebook\.com"
    r"|(login\.microsoftonline\.com|sts\.windows\.net)"
    r"/(common|consumers|organizations|9188040d-6c67-4c5b-b112-36a304b66dad)(/.*)?)/?",
    re.IGNORECASE,
)
#: Claims that say nothing about the person.
_SAME_FOR_ALL = frozenset(
    {"iss", "aud", "azp", "typ", "scope", "sid", "sub", "email_verified", "token_use"}
)


class SignInMisconfigured(RuntimeError):
    """The sign-in settings would let the wrong people in; arbora does not start."""


def signs_in_anybody(issuer: str) -> bool:
    """Whether the provider is known to sign in everybody who asks."""
    return _ANYBODY.fullmatch(issuer.strip()) is not None


def _listed_issuers() -> set[str]:
    from arbora.core.environment import read_env

    text = str(read_env("FASTMCP_SERVER_AUTH_JWT_ISSUER") or "")
    return {part.strip() for part in text.split(",") if part.strip()}


def _refuse_claim_of_all(setting: str, required: tuple[str, str] | None) -> None:
    if required and required[0] in _SAME_FOR_ALL:
        raise SignInMisconfigured(
            f"{setting} names {required[0]}, which every token of the provider has. "
            "Name a group, a role or a claim that only your people have."
        )


def check_sign_in_settings(config: RuntimeConfig) -> None:
    """Refuse settings that admit everybody or more than one provider.

    Raises:
        SignInMisconfigured: with a sentence that names the setting to change.
    """
    from arbora.core.environment import read_env
    from arbora.security.provider_claims import (
        REQUIRED_CLAIM,
        ClaimRuleInvalid,
        required_claim,
    )
    from arbora.security.tenant_rules import TenantRefused, configured_rules

    from .deployment_settings import ISSUER_ENV, provider_of

    _, issuer = provider_of(config)
    try:
        required = required_claim()
        configured_rules()
    except ClaimRuleInvalid as error:
        raise SignInMisconfigured(str(error)) from None
    except TenantRefused:
        raise SignInMisconfigured("ARBORA_TENANT_RULES can not be read") from None
    _refuse_claim_of_all(REQUIRED_CLAIM, required)
    if signs_in_anybody(issuer) and required is None:
        raise SignInMisconfigured(
            f"{issuer} signs in anybody. Set {REQUIRED_CLAIM} to the group or claim that "
            "your people have, for example groups=staff."
        )
    own = {str(config.auth_jwt_issuer or ""), str(read_env(ISSUER_ENV) or "")}
    if further := _listed_issuers() - own - {issuer}:
        raise SignInMisconfigured(
            "One identity provider can sign people in. FASTMCP_SERVER_AUTH_JWT_ISSUER names "
            f"{len(further)} more; remove what is not {issuer}."
        )


async def check_registered_provider(
    providers: Callable[[], Awaitable[Any]], config: RuntimeConfig
) -> None:
    """Compare the provider in the settings with the one of the engine's store.

    ``providers`` reads the engine's list. A store that nobody set up yet starts, so that
    the setup can run beside the service.

    Raises:
        SignInMisconfigured: the store belongs to another provider.
    """
    from .deployment_settings import provider_of
    from .installation import issuer_of, provider_in_use

    idp_id, issuer = provider_of(config)
    try:
        rows = await providers()
    except Exception as error:
        if getattr(error, "code", "") != _NOT_INITIALIZED:
            raise
        rows = ()
    held = provider_in_use(rows, idp_id)
    if held is None:
        logger.warning(
            "People can not sign in yet: the provider is not set up. Run on this host: %s",
            SETUP_COMMAND,
        )
        return
    registered = issuer_of(held)
    earlier_id = held.get("idp_id")
    if earlier_id != idp_id and registered == issuer:
        raise SignInMisconfigured(
            f"This installation knows the provider {issuer} as {earlier_id}, and the "
            f"settings now call it {idp_id}. Set the earlier name again, or everybody "
            f"starts as a new person: {SETUP_COMMAND} --accept-change does that."
        )
    if registered and registered != issuer:
        raise SignInMisconfigured(
            f"This installation was set up with the provider {registered}, and the settings "
            f"now name {issuer}. The people of the two providers are different people. To "
            f"change the provider, run {SETUP_COMMAND} --accept-change: everybody then "
            "starts as a new person, and earlier data stays with the earlier people."
        )


def who_may_enter(config: RuntimeConfig) -> str:
    """One sentence for the operator: who can sign in to this installation."""
    from arbora.security.provider_claims import required_claim

    from .deployment_settings import provider_of

    _, issuer = provider_of(config)
    required = required_claim()
    if required is None:
        return f"Everybody whom {issuer} signs in may enter."
    return (
        f"Everybody whom {issuer} signs in with the required {required[0]} may enter."
    )
