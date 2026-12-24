"""The steps of an onboarding pass, and the engine's refusal of one (ARBORA-FLEET-R064)."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator, Mapping
from types import MappingProxyType
from typing import Any, Final

#: The step that imports a connector's pack.
IMPORT_STEP: Final = "ConnectorPackImport"
#: The step that writes a connector's catalog nodes.
CATALOG_STEP: Final = "catalog"
#: The step that takes the finished pack of a release.
PACK_STEP: Final = "delivered pack"
#: The steps whose refusal has a state of its own.
_REFUSED_AT: Final = MappingProxyType(
    {CATALOG_STEP: "catalog_refused", PACK_STEP: "pack_refused"}
)

#: The engine's own detail when it could not classify a refusal.
_UNCLASSIFIED = "unclassified engine refusal"


class OnboardingStepRefused(Exception):
    """One onboarding step's refusal, with the engine refusal code (R064)."""

    def __init__(self, step: str, code: str, detail: str) -> None:
        self.step = step
        self.code = code
        self.detail = detail
        #: The engine's code of each violation of a rejected pack.
        self.violations: tuple[str, ...] = ()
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
    refusal = OnboardingStepRefused(step, code, detail[:400])
    refusal.violations = tuple(getattr(exc, "violations", ()))
    return refusal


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


class ProjectionFailed(RuntimeError):
    """A pack import committed and its projection did not apply (R041.19)."""

    def __init__(self, connector: str, code: str) -> None:
        super().__init__(f"{connector}: imported_projection_failed: {code}")
        self.connector = connector
        self.code = code


class ServerNotAnswering(RuntimeError):
    """A server did not answer its first handshake; it is asked again until it does."""

    def __init__(self, connector: str) -> None:
        super().__init__(f"{connector}: does not answer yet")


def run_time_failure(connector: str, code: str) -> ProjectionFailed | None:
    """The failed projection, unless the deployment names the server: then a note."""
    from arbora.fleet.configured_fleet import is_configured

    return None if is_configured(connector) else ProjectionFailed(connector, code)


def failure_state(report: Mapping[str, Any], error: Exception) -> tuple[str, str]:
    """The onboarding state and typed cause one failed pass records."""
    from scion_sdk.runner.errors import ReleaseVerificationError

    from arbora.fleet.connect_contract import ContractRefused

    contract = report.get("contract", {})
    if isinstance(error, ReleaseVerificationError):
        return "release_refused", error.code
    if contract.get("outcome") == "contract_rejected":
        return "contract_rejected", str(contract.get("reason", ""))
    if isinstance(error, ProjectionFailed):
        return "imported_projection_failed", error.code
    if isinstance(error, ContractRefused):
        return "contract_rejected", error.code
    return _step_state(error)


def _step_state(error: Exception) -> tuple[str, str]:
    """The state of a pass that a refused step or an unclassified fault ended."""
    if isinstance(error, OnboardingStepRefused) and error.step in _REFUSED_AT:
        return _REFUSED_AT[error.step], error.code
    if "expired" in str(error).lower():
        return "onboarding_failed", "authority_expired"
    return "onboarding_failed", type(error).__name__
