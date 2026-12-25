"""A delivery write is applied once, whatever is lost on the way (ARBORA-OPS-R896.15)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from itertools import product
from typing import Any

import pytest

from arbora.api.errors import _coverage_details
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import development_effects as effects
from arbora.api.ops.delivery_effect_state import (
    CALL_LIMIT_S,
    EDGES,
    DeliveryEvent,
    DeliveryRecord,
    DeliveryState,
    DeliveryTransitionRefused,
    transition,
)
from arbora.api.registry import Effect
from tests.api.test_delivery_ops_served import (
    _effect_context,
    _EffectFleet,
    _KvEngine,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R896.15")
_S = DeliveryState
STEP = {"delivery_id": "d1", "assignment_id": "a1", "step": "comment-1"}
WANTED = {
    **STEP,
    "effect_kind": "comment",
    "target": "org/repo#7",
    "payload_digest": "sha256:" + "a" * 64,
    "server": "github",
    "tool": "post_comment",
}
READ = {**STEP, "server": "github", "tool": "effect_status"}
OTHER = {**WANTED, "payload_digest": "sha256:" + "b" * 64}


@pytest.mark.parametrize(("state", "event"), list(product(_S, DeliveryEvent)))
def test_every_move_is_in_the_table_or_refused(
    state: DeliveryState, event: DeliveryEvent
) -> None:
    if (state, event) in EDGES:
        assert transition(state, event) is EDGES[(state, event)]
        return
    with pytest.raises(DeliveryTransitionRefused) as refused:
        transition(state, event)
    assert (refused.value.from_state, refused.value.event) == (state, event)


class Host:
    """The served operations over one engine store, a connector and a clock."""

    def __init__(self, patch: pytest.MonkeyPatch) -> None:
        self.kv, self.fleet, self.now = _KvEngine(), _EffectFleet(), 1_000_000
        self.context = _effect_context(self.fleet)
        patch.setattr(effects, "engine_send", self.kv)
        patch.setattr(effects, "_now_ms", lambda: self.now)

    async def apply(self, params: dict[str, Any] = WANTED) -> Any:
        return await effects.handle_delivery_effect(self.context, params, None)

    async def read(self, params: dict[str, Any] = READ) -> Any:
        return await effects.handle_delivery_effect_reconcile(
            self.context, params, None
        )

    async def refused(self, call: Callable[[], Awaitable[Any]]) -> OperationRefused:
        with pytest.raises(OperationRefused) as refused:
            await call()
        return refused.value

    def record(self) -> DeliveryRecord:
        return DeliveryRecord.decoded(self.kv.store["d1:a1:comment-1"][1])

    def sent(self) -> int:
        return sum(tool == "post_comment" for tool, _ in self.fleet.calls)


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> Host:
    return Host(monkeypatch)


async def _killed_while_sending(host: Host) -> None:
    """The process ends while the connector works; the connector never got the call."""

    async def hangs(*_args: Any, **_kwargs: Any) -> Any:
        await asyncio.Event().wait()

    works, host.fleet.call = host.fleet.call, hangs  # type: ignore[method-assign]
    call = asyncio.create_task(host.apply())
    while "d1:a1:comment-1" not in host.kv.store:
        await asyncio.sleep(0)
    await asyncio.sleep(0.01)
    call.cancel()
    await asyncio.gather(call, return_exceptions=True)
    host.fleet.call = works  # type: ignore[method-assign]


async def test_a_running_call_is_never_given_free(host: Host) -> None:
    await _killed_while_sending(host)
    assert host.record().state is _S.SENDING
    for call in (host.read, host.apply):
        refused = await host.refused(call)
        public = _coverage_details(refused.details)
        assert refused.code == "EFFECT_UNCERTAIN"
        assert public["reason"] == "the_call_may_still_run"
        assert 0 < public["retry_after_s"] <= CALL_LIMIT_S + 61
    assert host.fleet.calls == []  # the code host was not even asked


async def test_after_the_end_time_only_the_same_request_goes_out_again(
    host: Host,
) -> None:
    await _killed_while_sending(host)
    host.now += (CALL_LIMIT_S + 61) * 1000
    refused = await host.refused(host.apply)
    assert refused.details["reason"] == "nobody knows how the call ended"
    assert (await host.read())["state"] == "repeatable"

    conflict = await host.refused(lambda: host.apply(OTHER))
    assert conflict.code == "IDEMPOTENCY_CONFLICT" and host.sent() == 0
    assert (await host.apply())["state"] == "done" and host.sent() == 1


async def test_a_late_first_call_and_its_repetition_are_one_effect(host: Host) -> None:
    await _killed_while_sending(host)
    host.now += (CALL_LIMIT_S + 61) * 1000
    assert (await host.read())["state"] == "repeatable"
    late = await host.fleet.call(None, **effects.effect_call(WANTED))
    done = await host.apply()
    assert done["receipt"] == late["receipt"] and len(host.fleet.applied) == 1


async def test_a_refused_repetition_does_not_free_the_step(host: Host) -> None:
    await _killed_while_sending(host)
    host.now += (CALL_LIMIT_S + 61) * 1000
    await host.read()
    host.fleet.declared["post_comment"] = Effect.DESTRUCTIVE
    assert (await host.refused(host.apply)).code == "CONFIRMATION_REQUIRED"
    assert host.record().state is _S.REPEATABLE
    assert (await host.refused(lambda: host.apply(OTHER))).code == (
        "IDEMPOTENCY_CONFLICT"
    )


async def test_a_done_step_answers_only_its_own_request(host: Host) -> None:
    done = await host.apply()
    assert await host.apply() == done == await host.read()
    assert (await host.refused(lambda: host.apply(OTHER))).code == (
        "IDEMPOTENCY_CONFLICT"
    )
    assert host.sent() == 1


async def test_another_connector_can_not_settle_a_step(host: Host) -> None:
    host.fleet.lose_answer = True
    await host.refused(host.apply)
    refused = await host.refused(lambda: host.read({**READ, "server": "other"}))
    assert refused.code == "INVALID_ARGUMENT"
    assert host.record().state is _S.UNKNOWN
    assert (await host.read())["state"] == "done"


async def test_the_call_is_cut_off_in_its_own_process(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(effects, "CALL_LIMIT_S", 0.01)

    async def hangs(*_args: Any, **_kwargs: Any) -> Any:
        await asyncio.Event().wait()

    monkeypatch.setattr(host.fleet, "call", hangs)
    assert (await host.refused(host.apply)).code == "EFFECT_UNCERTAIN"
    assert host.record().state is _S.UNKNOWN


async def test_a_bad_receipt_leaves_the_outcome_unknown(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def bad(*_args: Any, **_kwargs: Any) -> Any:
        return {"receipt": {"effect_id": "e1"}}

    monkeypatch.setattr(host.fleet, "call", bad)
    assert (await host.refused(host.apply)).code == "RECEIPT_MISMATCH"
    assert host.record().state is _S.UNKNOWN
