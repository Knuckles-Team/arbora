"""Telegram conflict behavior across the Arbora adapter and AU router."""

from __future__ import annotations

import asyncio
import types
from collections.abc import AsyncIterator
from typing import Any

import pytest

from arbora.messaging.models import EventType
from arbora.messaging.router import InboundRouter

from ._fakes import synthetic_token


def _msg_event() -> Any:
    return types.SimpleNamespace(event_type=EventType.MESSAGE)


# ── Telegram getUpdates 409 (Conflict) handling ──────────────────────────────


@pytest.mark.spec("ARBORA-MESSAGING-R800.7")
async def test_telegram_conflict_propagates_and_stops_poller_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 409 on the first ``getUpdates`` must leave no poller running and
    PROPAGATE to the supervisor — not be swallowed."""
    from arbora.messaging.backends.telegram import TelegramBackend, TelegramConflict
    from arbora.messaging.models import MessagingConfig

    monkeypatch.setenv("MESSAGING_WEBHOOK_BASE_URL", "")  # force the polling path
    calls: list[str] = []

    backend = TelegramBackend(
        MessagingConfig(token=synthetic_token("123456789", ":", "SECRETPART"))
    )
    backend._connected = True

    async def _call(method: str, payload: Any = None, **_: Any) -> Any:
        calls.append(method)
        if method == "getUpdates":
            raise TelegramConflict("getUpdates: terminated by other request", 409)
        return True

    monkeypatch.setattr(backend, "_call", _call)

    with pytest.raises(TelegramConflict):
        await backend._start_intake()

    assert backend._polling is False  # not left half-open
    assert backend._intake_task is None  # no poller task leaked
    assert calls == ["deleteWebhook", "getUpdates"]


async def test_telegram_conflict_reaches_supervisor_and_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FIX 1 end-to-end (mocked): a Telegram ``listen()`` that raises ``Conflict`` once is
    restarted by the supervisor and then serves — proving the 409 no longer permanently
    kills the listener."""
    from arbora.messaging.backends.telegram import TelegramBackend, TelegramConflict
    from arbora.messaging.models import MessagingConfig

    conflict_cls = TelegramConflict
    monkeypatch.setenv("MESSAGING_LISTEN_BACKOFF_BASE_S", "0.01")
    monkeypatch.setenv("MESSAGING_LISTEN_BACKOFF_MAX_S", "0.02")

    backend = TelegramBackend(MessagingConfig(token="1:x"))
    backend._connected = True

    calls: list[int] = []
    event = _msg_event()

    async def _listen() -> AsyncIterator[Any]:
        calls.append(1)
        if len(calls) == 1:
            raise conflict_cls("409 restart race")
        yield event

    # Replace listen() with the scripted async generator (no real Telegram app needed).
    monkeypatch.setattr(backend, "listen", _listen)

    router = InboundRouter()
    router._running = True

    received: list[Any] = []

    async def handler(ev: Any, _b: Any) -> None:
        received.append(ev)
        router._running = False

    router.set_default_handler(handler)

    await asyncio.wait_for(router._supervise_backend(backend), timeout=5)

    assert len(calls) == 2  # Conflict on attempt 1, restarted, served on attempt 2
    assert received == [event]
