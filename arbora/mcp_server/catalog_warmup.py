"""Warm the catalog authorities off the boot path (ARBORA-FLEET-R078).

Composing the catalog authorities proves arbora's semantic content and reads
the verified fleet catalog from the engine. On a busy store one of those
engine calls can take minutes, and a timeout used to escape ``asyncio.run``
and exit the process before it ever bound its port: the pod restarted into the
same wait and served nothing. Boot now binds and serves at once; this module
composes the catalog on a background thread, retries a failure with a capped
backoff, and never lets an error leave the thread. Until the catalog is ready
a request that needs it gets the typed, retryable ``UNAVAILABLE`` refusal
(``catalog warming``), and ``/health/ready`` reports the state.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable, Coroutine
from typing import Any, Literal

from arbora.mcp_server.host_caches import WarmupSlot
from arbora.security.error_surface import carry_errors

__all__ = ["CatalogWarmup", "start_catalog_warmup"]

logger = logging.getLogger(__name__)

CatalogStatus = Literal["warming", "retrying", "ready", "stopped"]

#: First retry delay; each retry doubles it up to the cap.
RETRY_BASE_S = 5.0
RETRY_CAP_S = 300.0


def _closed_code(exc: BaseException) -> str:
    """The code of a refusal of the publication gate or of a pack, else nothing."""
    from scion_sdk.artifacts.delivered_pack import DeliveredPackError

    from arbora.api.domain.fleet.mcp_resource_reconciliation import (
        PublicationRefusedError,
    )

    if isinstance(exc, PublicationRefusedError):
        return exc.result.reason or ""
    return exc.code if isinstance(exc, DeliveredPackError) else ""


def _failure_label(exc: BaseException) -> str:
    """The exception class name, with the closed code of a refusal."""
    return ":".join(filter(None, (type(exc).__name__, _closed_code(exc))))


def _needs_fresh_receipt(exc: BaseException) -> bool:
    """Whether the publication gate refused only the age or absence of the receipt."""
    from arbora.api.domain.fleet.mcp_resource_reconciliation import (
        PublicationRefusedError,
    )

    return isinstance(exc, PublicationRefusedError) and exc.result.reason in {
        "stale",
        "missing",
    }


class CatalogWarmup:
    """The background composition and its typed, observable state."""

    def __init__(
        self,
        compose: Callable[[], Coroutine[Any, Any, Any]],
        *,
        beside: Callable[[], None] | None = None,
        reestablish: Callable[[], None] | None = None,
        renew_receipt: Callable[[], Coroutine[Any, Any, Any]] | None = None,
        retry_base_s: float = RETRY_BASE_S,
        retry_cap_s: float = RETRY_CAP_S,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._compose = compose
        self._beside = beside
        self._reestablish = reestablish
        self._renew_receipt = renew_receipt
        self._retry_base_s = retry_base_s
        self._retry_cap_s = retry_cap_s
        self._clock = clock
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {
            "status": "warming",
            "attempts": 0,
            "since": clock(),
        }

    def state(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _set(self, **values: Any) -> None:
        with self._lock:
            self._state.update(values)

    def _attempt(self) -> bool:
        """One composition; ``True`` once the catalog is ready."""
        attempts = self.state()["attempts"] + 1
        self._set(attempts=attempts)
        try:
            self._compose_once()
        except Exception as exc:  # every failure is retried
            # A class name, plus the closed refusal code when the publication gate
            # refused or an own pack does not fit: the readiness route is
            # unauthenticated, and the code is one of a fixed set, never free text.
            label = _failure_label(exc)
            self._set(status="retrying", last_error=label)
            logger.warning(
                "catalog warm-up attempt %d failed: %s",
                attempts,
                label,
                exc_info=True,
            )
            return False
        self._set(status="ready", ready_at=self._clock(), last_error=None)
        logger.info("catalog authorities ready after %d attempt(s)", attempts)
        return True

    def _compose_once(self) -> None:
        """Compose once; re-establish an expired session and compose again.

        A warm-up outlives the credential it started with (the backoff alone
        reaches minutes). An expired session is not a catalog fault, so it is
        renewed and the composition repeats at once instead of failing every
        later attempt with the same expired session.
        """
        from arbora.security.session import SessionExpiredError

        try:
            self._compose_with_receipt()
        except SessionExpiredError:
            if self._reestablish is None:
                raise
            logger.info("catalog warm-up: engine session expired; re-establishing")
            self._reestablish()
            self._compose_with_receipt()

    def _compose_with_receipt(self) -> None:
        """Compose; when only the receipt has aged out, renew it and compose again.

        The onboarding renews a receipt too, but only for a connector that it reaches,
        so the warm-up does not wait for it (ARBORA-FLEET-R027.11).
        """
        try:
            asyncio.run(self._compose())
        except Exception as refusal:
            if self._renew_receipt is None or not _needs_fresh_receipt(refusal):
                raise
            logger.info("catalog warm-up: the receipt has aged out; renewing it")
            asyncio.run(self._renew_receipt())
            asyncio.run(self._compose())

    def _start_beside(self) -> None:
        """Start what needs no catalog, so neither waits for the other."""
        if self._beside is None:
            return
        try:
            self._beside()
        except Exception as exc:  # serving outlives it
            logger.warning(
                "the start beside the warm-up failed: %s", exc, exc_info=True
            )

    def run(self) -> None:
        """Compose until ready or stopped; never raises."""
        self._start_beside()
        delay = self._retry_base_s
        while not self._stop.is_set():
            if self._attempt():
                return
            if self._stop.wait(delay):
                break
            delay = min(delay * 2, self._retry_cap_s)
        self._set(status="stopped")

    def start(self) -> threading.Thread:
        thread = threading.Thread(
            target=carry_errors(self.run), name="catalog-warmup", daemon=True
        )
        thread.start()
        return thread

    def stop(self) -> None:
        self._stop.set()


def start_catalog_warmup(
    slot: WarmupSlot,
    compose: Callable[[], Coroutine[Any, Any, Any]],
    *,
    beside: Callable[[], None] | None = None,
    reestablish: Callable[[], None] | None = None,
    renew_receipt: Callable[[], Coroutine[Any, Any, Any]] | None = None,
) -> CatalogWarmup:
    """Start the host's warm-up and make it the state ``slot`` reports."""
    warmup = CatalogWarmup(
        compose, beside=beside, reestablish=reestablish, renew_receipt=renew_receipt
    )
    slot.bind(warmup)
    warmup.start()
    return warmup
