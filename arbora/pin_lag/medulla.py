"""The medulla capability guard for what the released engine still lacks (PIN-LAG).

Arbora pins released medulla 3.3.6, which carries every engine method and request shape
Arbora uses except the ones guarded here; delete each guard with the re-pin that carries it:

- ``FamilyAnswerCredentialReuse`` (ARBORA-IDENTITY-R023.3): the typed ``credential_reuse``
  ``Decide`` answer, checked by :func:`require_models`.
- ``DelegationRecord.agent`` (ARBORA-A2A-R001.2.2.5): the same engine lets a person's own
  request name the delegation of a run, checked by :func:`own_delegation_served`.
"""

from __future__ import annotations

from collections.abc import Iterable

from arbora.pin_lag.unavailable import PinLagUnavailable

__all__ = [
    "PinLagUnavailable",
    "missing_model",
    "own_delegation_served",
    "require_models",
]


def missing_model(names: Iterable[str]) -> str | None:
    """The first request shape the pinned engine lacks, or ``None`` when all are declared."""
    from medulla.generated import models

    return next((name for name in names if not hasattr(models, name)), None)


def own_delegation_served() -> bool:
    """Whether a request of a person may name the delegation of that person's own run.

    An engine without it refuses each request that names one.
    """
    from medulla.generated.models import DelegationRecord

    return "agent" in DelegationRecord.model_fields


def require_models(names: Iterable[str]) -> None:
    """Return once the pinned engine declares every request shape, else name the first missing."""
    first = missing_model(names)
    if first is not None:
        raise PinLagUnavailable(first)
