"""The medulla capability guard for what the released engine still lacks (PIN-LAG).

Arbora pins released medulla 3.3.6, which carries every engine method and request shape
Arbora uses except the ones guarded here; delete each guard with the re-pin that carries it:

- ``FamilyAnswerCredentialReuse`` (ARBORA-IDENTITY-R023.3): the typed ``credential_reuse``
  ``Decide`` answer, checked by :func:`require_models`.
- ``MethodReadSpanParams.toc_digest`` (ARBORA-OPS-R854): the listing digest of a read span,
  checked by :func:`require_model_field`.
"""

from __future__ import annotations

from collections.abc import Iterable

from arbora.pin_lag.unavailable import PinLagUnavailable

__all__ = [
    "PinLagUnavailable",
    "missing_model",
    "require_model_field",
    "require_models",
]


def missing_model(names: Iterable[str]) -> str | None:
    """The first request shape the pinned engine lacks, or ``None`` when all are declared."""
    from medulla.generated import models

    return next((name for name in names if not hasattr(models, name)), None)


def require_models(names: Iterable[str]) -> None:
    """Return once the pinned engine declares every request shape, else name the first missing."""
    first = missing_model(names)
    if first is not None:
        raise PinLagUnavailable(first)


def require_model_field(model: str, field: str) -> None:
    """Return once the pinned request shape carries ``field``, else name ``Model.field``."""
    from medulla.generated import models

    declared = getattr(getattr(models, model, None), "model_fields", {})
    if field not in declared:
        raise PinLagUnavailable(f"{model}.{field}")
