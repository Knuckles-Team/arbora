"""The steps of an onboarding pass, and the engine's refusal of one (ARBORA-FLEET-R064)."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Final

#: The step that imports a connector's pack.
IMPORT_STEP: Final = "ConnectorPackImport"
#: The step that writes a connector's catalog nodes.
CATALOG_STEP: Final = "catalog"

#: The engine's own detail when it could not classify a refusal.
_UNCLASSIFIED = "unclassified engine refusal"


class OnboardingStepRefused(Exception):
    """One onboarding step's refusal, with the engine refusal code (R064)."""

    def __init__(self, step: str, code: str, detail: str) -> None:
        self.step = step
        self.code = code
        self.detail = detail
        hint = " (engine-side classification gap)" if _UNCLASSIFIED in detail else ""
        super().__init__(f"{step} refused {code}: {detail}{hint}")


def step_refusal(step: str, exc: Exception) -> OnboardingStepRefused | None:
    """The engine's refusal of a step; ``None`` for a fault without a code."""
    code = getattr(exc, "code", None)
    if not isinstance(code, str) or not code:
        return None
    detail = str(getattr(exc, "detail", None) or getattr(exc, "message", "") or "")
    if not detail:
        detail = str(exc).removeprefix(f"{code}: ")
    return OnboardingStepRefused(step, code, detail[:400])


@contextlib.contextmanager
def onboarding_step(step: str) -> Iterator[None]:
    """Label an engine refusal with the onboarding step that met it.

    The engine refusal code (``EngineResponseError.code``) is kept as is,
    never folded into a generic message (ARBORA-FLEET-R064).
    """

    try:
        yield
    except OnboardingStepRefused:
        raise
    except Exception as exc:
        refusal = step_refusal(step, exc)
        if refusal is None:
            raise
        raise refusal from exc
