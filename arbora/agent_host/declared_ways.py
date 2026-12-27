"""What arbora declares for its runs, and where it counts what they went without.

The harness takes a second way only with a declaration (MERISTEM-RUN-R040). Arbora gives it
the kinds of its own codes, so no refusal of arbora can be covered, and counts each taken way
for its metrics (ARBORA-A2A-R051.1).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from arbora.api.error_kinds import ERROR_KINDS
from arbora.observability.gateway_metrics import WENT_WITHOUT

__all__ = ["RunWays"]


class RunWays:
    """The ``RunAlternatives`` of the harness for every run of this host."""

    def declared(self) -> Sequence[Any]:
        """Arbora has no way of its own yet; those of the harness stand."""
        return ()

    def withdrawn(self) -> Collection[str]:
        return ()

    def fault_kinds(self) -> Mapping[str, str]:
        return {str(code): kind for code, kind in ERROR_KINDS.items()}

    def counted(self, entry: Mapping[str, Any]) -> None:
        WENT_WITHOUT.labels(step=str(entry.get("for") or "record")).inc()
