"""The identity names a deployment supplies (ARBORA-IDENTITY-R015).

The runbook in ``docs/identity.md`` tells an operator to deliver ``ARBORA_IDENTITY_ISSUER``
and ``ARBORA_IDENTITY_TENANT``. This module is the one place that reads them.
"""

from __future__ import annotations

from dataclasses import dataclass

from arbora.core.environment import read_env
from arbora.security.tenant_rules import configured_rules

ISSUER_ENV = "ARBORA_IDENTITY_ISSUER"
TENANT_ENV = "ARBORA_IDENTITY_TENANT"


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
