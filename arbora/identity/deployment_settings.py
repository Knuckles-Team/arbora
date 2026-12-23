"""The identity names a deployment supplies (ARBORA-IDENTITY-R015).

The runbook in ``docs/identity.md`` tells an operator to deliver ``ARBORA_IDENTITY_ISSUER``
and ``ARBORA_IDENTITY_TENANT``. This module is the one place that reads them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from arbora.core.environment import read_env
from arbora.security.tenant_rules import configured_rules

if TYPE_CHECKING:
    from arbora.core.settings import RuntimeConfig

ISSUER_ENV = "ARBORA_IDENTITY_ISSUER"
TENANT_ENV = "ARBORA_IDENTITY_TENANT"
#: The issuer of arbora's own tokens when no other name is set.
OWN_ISSUER = "urn:arbora:issuer"


@dataclass(frozen=True, slots=True)
class IdentityDeployment:
    """The issuer and tenant overrides."""

    issuer: str | None
    tenant: str | None

    def report(self) -> dict[str, object]:
        """The doctor view: names present or absent, never a secret value."""
        return {
            ISSUER_ENV: self.issuer is not None,
            TENANT_ENV: self.tenant is not None,
        }


def _providers() -> dict[str, Any]:
    from .federated import oidc_providers

    return oidc_providers(str(read_env("ARBORA_IDENTITY_OIDC_PROVIDERS") or ""))


def provider_of(config: RuntimeConfig) -> tuple[str, str]:
    """``(registry id, issuer)`` of the one provider that signs people in.

    The browser's provider entry names the issuer. Without one, it is the issuer whose
    tokens the doors accept.
    """
    entry = _providers().get(config.auth_idp_id)
    issuer = entry.issuer if entry else str(config.auth_jwt_issuer or "")
    return config.auth_idp_id, issuer


def own_issuer(provider: str) -> str:
    """The name in the tokens that arbora signs itself; never the provider's name.

    Raises:
        SignInMisconfigured: the setting gives arbora the name of the provider.
    """
    from .sign_in_checks import SignInMisconfigured

    named = _text(ISSUER_ENV)
    if named and named.rstrip("/") == provider.rstrip("/"):
        raise SignInMisconfigured(
            f"{ISSUER_ENV} names the identity provider. Remove it, or give arbora a name "
            "of its own: the two sign different tokens with different keys."
        )
    return named or OWN_ISSUER


def _text(name: str) -> str | None:
    value = str(read_env(name, "") or "").strip()
    return value or None


def identity_deployment() -> IdentityDeployment:
    """Read both names afresh; nothing is cached.

    An invalid ``ARBORA_TENANT_RULES`` refuses here, at start (ARBORA-IDENTITY-R033.1).
    """
    configured_rules()
    return IdentityDeployment(
        issuer=_text(ISSUER_ENV),
        tenant=_text(TENANT_ENV),
    )
