"""An outbox topic the engine does not serve is reported once, never an ERROR per tick.

The released engine pulls only the memory-event topics. A consumer of any other
topic records the engine's refusal, logs once at info, stops pulling, and names the
topic in the ``outbox_consumers`` readiness detail (ARBORA-OPS-R855.3.1).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest
from medulla.client import EngineResponseError

from arbora.api.domain.fleet.outbox_consumer import OutboxConsumer, OutboxRunner

pytestmark = pytest.mark.spec("ARBORA-OPS-R855.3.1")


class _Engine:
    """An engine that serves no outbox topic of arbora's."""

    def __init__(self) -> None:
        self.pulls = 0

    async def send(self, method: str, params: dict[str, Any]) -> Any:
        self.pulls += 1
        raise EngineResponseError("ACCESS_DENIED", "not a memory event topic")


async def _handle(event: Any) -> None:
    raise AssertionError("no event is served")


def _runner(engine: _Engine) -> OutboxRunner:
    consumers = (
        OutboxConsumer(
            "catalog.trust_flag",
            "arbora-trust-flags",
            _handle,
            "catalog_trust_flag_unavailable",
        ),
    )
    return OutboxRunner(consumers, engine.send, graph="g", interval_s=1.0)


def test_an_unserved_topic_logs_once_at_info_and_reports_readiness(
    caplog: pytest.LogCaptureFixture,
) -> None:
    engine = _Engine()
    runner = _runner(engine)
    with caplog.at_level(logging.INFO):
        for _ in range(3):
            assert asyncio.run(runner.run_once()) == {"catalog.trust_flag": 0}
    assert engine.pulls == 1, "an unserved topic is not pulled again"
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    notices = [r for r in caplog.records if "does not serve topic" in r.getMessage()]
    assert len(notices) == 1 and notices[0].levelno == logging.INFO
    probe = runner.probe()
    assert probe["status"] == "degraded"
    assert probe["detail"] == {"catalog_trust_flag_unavailable": True}


def test_a_served_topic_reports_ok() -> None:
    assert _runner(_Engine()).probe() == {"name": "outbox_consumers", "status": "ok"}


def test_another_engine_refusal_is_still_an_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def broken(method: str, params: dict[str, Any]) -> Any:
        raise EngineResponseError("INTERNAL", "boom")

    runner = OutboxRunner(
        (OutboxConsumer("t", "c", _handle),), broken, graph="g", interval_s=1.0
    )
    with caplog.at_level(logging.ERROR):
        asyncio.run(runner.run_once())
    assert "tick failed" in caplog.text
    assert runner.unavailable == {}
