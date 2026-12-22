"""Report a trace export that the collector refuses (ARBORA-HOST-R008.1009).

The OpenTelemetry exporter writes one error for each batch. A collector that refuses
the credentials would so fill the log, or be missed in it. This wrapper logs a change
once, with the status and the host, and counts every lost batch.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlsplit

from arbora.observability.gateway_metrics import _counter

__all__ = ["RefusalReport", "quiet_exporter_log"]

logger = logging.getLogger(__name__)

EXPORT_FAILED = _counter(
    "arbora_trace_export_failed_total",
    "Trace batches the collector did not accept, by HTTP status or 'unreachable'.",
    ("status",),
)
_EXPORTER_LOGGER = "opentelemetry.exporter.otlp.proto.http.trace_exporter"


def quiet_exporter_log() -> None:
    """Silence the exporter's own error per batch; this module reports instead."""
    logging.getLogger(_EXPORTER_LOGGER).setLevel(logging.CRITICAL)


class RefusalReport:
    """A span exporter that says once why the collector takes no spans."""

    def __init__(self, endpoint: str) -> None:
        self._host = urlsplit(endpoint).hostname or "unknown"
        self._inner: Any = None
        self._status = ""
        self._reported = ""

    def session(self) -> Any:
        """The HTTP session of the exporter; it notes the status of each answer."""
        import requests

        session = requests.Session()
        session.hooks["response"].append(self._note)
        return session

    def wrap(self, inner: Any) -> RefusalReport:
        """Report for ``inner``, the exporter that uses :meth:`session`."""
        self._inner = inner
        return self

    def _note(self, response: Any, *_args: Any, **_kwargs: Any) -> None:
        self._status = str(response.status_code)

    def export(self, spans: Any) -> Any:
        self._status = "unreachable"
        result = self._inner.export(spans)
        if getattr(result, "name", "") == "SUCCESS":
            self._recovered()
        else:
            EXPORT_FAILED.labels(status=self._status).inc()
            self._refused()
        return result

    def _refused(self) -> None:
        if self._status != self._reported:
            logger.warning(
                "trace export refused (host=%s status=%s); no trace is stored until "
                "this is fixed",
                self._host,
                self._status,
            )
        self._reported = self._status

    def _recovered(self) -> None:
        if self._reported:
            logger.info("trace export works again (host=%s)", self._host)
        self._reported = ""

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return bool(self._inner.force_flush(timeout_millis))
