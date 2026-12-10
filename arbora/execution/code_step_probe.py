"""Whether ``execution.run`` can run here, probed once (ARBORA-PTE-R008).

The harness code step needs every sandbox layer, its own network namespace
first. The probe runs the harness's own layer probe once -- one trial launch
of the code step's launcher -- and the runtime health report carries the
answer as the ``code_step`` check: available, or ``UNAVAILABLE`` naming each
missing layer. A host or container that cannot give the code step its own
namespace says so in its health output instead of failing each call.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from typing import Any

LayerProbe = Callable[[], Sequence[str]]


def harness_layer_probe() -> Sequence[str]:
    """The missing layers the harness reports, or the code step itself."""
    try:
        from meristem.runtime.program_sandbox import probe_layers
    except ImportError:
        return ("code_step",)
    return probe_layers()


class CodeStepCapability:
    """The once-probed ``code_step`` health check for ``execution.run``."""

    def __init__(self, probe: LayerProbe = harness_layer_probe) -> None:
        self._probe = probe
        self._lock = threading.Lock()
        self._missing: tuple[str, ...] | None = None

    def missing(self) -> tuple[str, ...]:
        """Each missing layer, probed on first use and then held."""
        with self._lock:
            if self._missing is None:
                try:
                    self._missing = tuple(self._probe())
                except (OSError, RuntimeError, ValueError) as exc:
                    # A broken probe is never available.
                    self._missing = (f"probe:{type(exc).__name__}",)
            return self._missing

    def check(self, _session: Any = None) -> dict[str, Any]:
        """The runtime health entry: informational, never failing liveness."""
        missing = self.missing()
        if not missing:
            return {
                "status": "ok",
                "detail": {"operation": "execution.run", "state": "available"},
            }
        return {
            "status": "degraded",
            "reason": "execution.run is UNAVAILABLE: the code step sandbox lacks "
            + ", ".join(missing),
            "detail": {
                "operation": "execution.run",
                "state": "UNAVAILABLE",
                "layers": list(missing),
            },
        }


__all__ = ["CodeStepCapability", "harness_layer_probe"]
