"""What arbora checks about sign-in before it serves (ARBORA-IDENTITY-R056).

A person is the pair of a provider and its subject. Arbora therefore serves one provider,
and it refuses to start when the provider in its settings is not the one that the engine's
store was set up with: an equal subject would inherit another person's data.
"""

from __future__ import annotations

import logging
import re

from arbora.core.settings import RuntimeConfig

__all__ = [
    "SignInMisconfigured",
    "check_sign_in_settings",
    "signs_in_anybody",
    "who_may_enter",
]

logger = logging.getLogger(__name__)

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
_SAME_FOR_ALL = frozenset({"iss", "aud", "azp"})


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
