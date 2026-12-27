"""The engine-backed store for anomalous gateway metric windows (ARBORA-HOST-R039.4.1).

The gateway's latency trend keeps an anomalous window as evidence. This store writes
that window to the engine as one content-addressed media blob. The write is the host's
own, so it goes through the host's service caller and carries ``blob:write`` only; it
never uses the identity of a request. The host composition binds the store into
``GatewayTrend``; nothing reaches it through a module name.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

__all__ = ["EVIDENCE_SCOPES", "EngineMetricEvidence"]

#: The one right the evidence write needs.
EVIDENCE_SCOPES = frozenset({"blob:write"})


class HostWriter(Protocol):
    """The part of the host's service caller that this store uses."""

    async def tenants(self) -> Sequence[str]: ...

    async def send(
        self,
        tenant: str,
        method: str,
        params: Mapping[str, Any],
        *,
        scopes: frozenset[str],
        key: str | None = None,
    ) -> Any: ...


class EngineMetricEvidence:
    """Stores one metric window as engine media, keyed by the window's own digest."""

    def __init__(self) -> None:
        self._callers: HostWriter | None = None

    def bind(self, callers: HostWriter) -> None:
        """Bind the host's service caller, once the served invocation exists."""
        self._callers = callers

    async def store_metric_window_evidence(
        self,
        data: bytes,
        *,
        metric: str,
        start_ms: int,
        end_ms: int,
        mime_type: str,
        source: str,
    ) -> str:
        """Write the window and return its engine digest; refuse without a caller."""
        if self._callers is None:
            raise RuntimeError("no service caller to store metric evidence with")
        envelope = json.dumps(
            {
                "metric": metric,
                "source": source,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "mime_type": mime_type,
                "window": data.decode("utf-8"),
            },
            sort_keys=True,
        ).encode("utf-8")
        (tenant,) = await self._callers.tenants()
        return str(
            await self._callers.send(
                tenant,
                "MediaPut",
                {"media_type": "application/json", "data": envelope},
                scopes=EVIDENCE_SCOPES,
                key=f"metric-window:{hashlib.sha256(envelope).hexdigest()}",
            )
        )
