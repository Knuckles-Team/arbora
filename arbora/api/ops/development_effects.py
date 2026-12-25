"""Delivery writes to the code host are governed effects (ARBORA-OPS-R896.11).

Every outside write of a delivery (push, open, comment, thread reply, thread resolve, close, arm,
disarm) is one governed effect ``{effect_kind, target, payload_digest, idempotency_key}`` whose
key is ``delivery_id:assignment_id:step``. The effect's reservation lives in the engine key-value
store; its states and moves are in ``delivery_effect_state``. A lost answer is ``unknown``: a
retry refuses ``EFFECT_UNCERTAIN`` until a read of the connector (``reconcile``) finds the
receipt, or finds nothing and lets the same request be sent again with the same key. Arbora
keeps no other effect log.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Literal

from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_write_op
from arbora.api.ops.delivery_effect_state import (
    CALL_LIMIT_S,
    DeliveryEvent,
    DeliveryRecord,
    DeliveryState,
)
from arbora.api.ops.engine_calls import engine_send, unavailable

EFFECT_KINDS = (
    "push",
    "open",
    "comment",
    "thread_reply",
    "thread_resolve",
    "close",
    "arm",
    "disarm",
)
NAMESPACE = "development.delivery.effect"
WRITE_SCOPE = "lifecycle:write"
EffectKind = Literal[
    "push",
    "open",
    "comment",
    "thread_reply",
    "thread_resolve",
    "close",
    "arm",
    "disarm",
]
_ID = Field(min_length=1, max_length=128)


class DeliveryEffectParams(Params):
    delivery_id: str = _ID
    assignment_id: str = _ID
    step: str = _ID
    effect_kind: EffectKind
    target: str = Field(min_length=1, max_length=512)
    payload_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    server: str = _ID
    tool: str = _ID


class ReconcileParams(Params):
    delivery_id: str = _ID
    assignment_id: str = _ID
    step: str = _ID
    server: str = _ID
    tool: str = _ID


class EffectReceipt(Params):
    idempotency_key: str
    state: DeliveryState
    receipt: dict[str, Any] | None = None


def delivery_effect_key(delivery_id: str, assignment_id: str, step: str) -> str:
    """The idempotency key of one delivery effect."""
    return f"{delivery_id}:{assignment_id}:{step}"


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _uncertain(reason: str, next_step: str, **more: Any) -> OperationRefused:
    said = {"reason": reason, "next_step": next_step, **more}
    return OperationRefused("EFFECT_UNCERTAIN", said)


class _Step:
    """The record of one step in the engine; each move is one compare-and-set."""

    def __init__(self, context: Any, params: Mapping[str, Any]) -> None:
        self.key = delivery_effect_key(
            params["delivery_id"], params["assignment_id"], params["step"]
        )
        self._context = context
        self._at = {"namespace": NAMESPACE, "key": self.key}
        self._version = 0
        self.record = DeliveryRecord()

    async def read(self) -> None:
        """Take the record as it counts now."""
        entry = await engine_send(self._context, "KvGet", self._at)
        if isinstance(entry, Mapping) and entry.get("value") is not None:
            self._version = int(entry.get("version", 1))
            kept = DeliveryRecord.decoded(bytes(entry["value"]))
            self.record = kept.seen_at(_now_ms())

    async def move(self, event: DeliveryEvent, **changes: Any) -> None:
        """Make one move; a record that changed meanwhile refuses it."""
        after = self.record.after(event, **changes)
        write = {"expected_version": self._version, "new": after.encoded()}
        swapped = await engine_send(self._context, "KvCas", {**self._at, **write})
        if isinstance(swapped, Mapping) and swapped.get("swapped") is False:
            raise _uncertain(
                "another call changed the step", "Read the state of the step again."
            )
        self._version += 1
        self.record = after

    def result(self) -> dict[str, Any]:
        done = self.record.receipt
        return {
            "idempotency_key": self.key,
            "state": self.record.state.value,
            "receipt": dict(done) if done else None,
        }

    def require_free(self, request: Mapping[str, Any]) -> None:
        """Refuse a request that must not go out now."""
        if self.record.other_than(request):
            raise OperationRefused(
                "IDEMPOTENCY_CONFLICT", {"reason": "the step has another request"}
            )
        self.require_ended()
        if self.record.state is DeliveryState.UNKNOWN:
            raise _uncertain(
                "nobody knows how the call ended",
                "Read the code host with development.delivery.effect.reconcile.",
            )

    def require_ended(self) -> None:
        """Refuse while the process of the call may still be making it."""
        if left := self.record.running_ms(_now_ms()):
            raise _uncertain(
                "the call may still run",
                "Try again after this time.",
                retry_after_s=left // 1000 + 1,
            )


def _receipt(answer: Any) -> dict[str, Any]:
    value = answer.get("value", answer) if isinstance(answer, Mapping) else None
    receipt = value.get("receipt") if isinstance(value, Mapping) else None
    if not isinstance(receipt, Mapping) or not all(
        isinstance(receipt.get(f), str) and receipt[f]
        for f in ("effect_id", "provider_ref", "applied_at")
    ):
        raise OperationRefused("RECEIPT_MISMATCH", {})
    return {f: receipt[f] for f in ("effect_id", "provider_ref", "applied_at")}


def effect_call(params: Mapping[str, Any]) -> dict[str, Any]:
    """The connector call that applies one delivery effect."""
    key = delivery_effect_key(
        params["delivery_id"], params["assignment_id"], params["step"]
    )
    named = {name: params[name] for name in ("effect_kind", "target", "payload_digest")}
    request = {**named, "idempotency_key": key}
    return {
        "server": params["server"],
        "tool": params["tool"],
        "arguments": {"request": request},
    }


#: Refusals that come before the connector is asked, so the step may be tried again.
_NOTHING_SENT = frozenset(
    {
        "CONFIRMATION_REQUIRED",
        "DIRECT_CALL_REQUIRED",
        "POLICY_DENIED",
        "PRINCIPAL_NOT_ALLOWED",
        "SCOPE_REQUIRED",
        "UNKNOWN_TOOL",
    }
)


def _request(params: Mapping[str, Any]) -> dict[str, Any]:
    """What a step stands for: one payload for one target at one connector."""
    names = ("effect_kind", "target", "payload_digest", "server", "tool")
    return {name: params[name] for name in names}


async def _sent(context: Any, params: Mapping[str, Any], step: _Step) -> dict[str, Any]:
    """Call the connector for a reserved step; the record says how that ended."""
    from arbora.api.ops.nested_invoke import ConnectorCallFailed
    from arbora.api.ops.research import FleetCaller

    call = FleetCaller(context).call(**effect_call(params), read_only=False)
    try:
        async with asyncio.timeout(CALL_LIMIT_S):
            return _receipt(await call)
    except (ConnectorCallFailed, TimeoutError):
        await step.move(DeliveryEvent.LOSE)
        raise _uncertain(
            "nobody knows how the call ended",
            "Read the code host with development.delivery.effect.reconcile.",
        ) from None
    except OperationRefused as refused:
        unsent = refused.code in _NOTHING_SENT
        await step.move(DeliveryEvent.REFUSE if unsent else DeliveryEvent.LOSE)
        raise


async def handle_delivery_effect(
    context: Any, params: Mapping[str, Any], op: Any
) -> dict[str, Any]:
    """Apply one effect once: a done step returns its receipt, an open one refuses."""
    step, request = _Step(context, params), _request(params)
    await step.read()
    step.require_free(request)
    if step.record.state is not DeliveryState.DONE:
        ends = _now_ms() + CALL_LIMIT_S * 1000
        await step.move(DeliveryEvent.RESERVE, request=request, ends_at_ms=ends)
        receipt = await _sent(context, params, step)
        await step.move(DeliveryEvent.CONFIRM, receipt=receipt)
    return step.result()


async def handle_delivery_effect_reconcile(
    context: Any, params: Mapping[str, Any], op: Any
) -> dict[str, Any]:
    """Read the connector for a step whose answer was lost, and record what it knows."""
    step = _Step(context, params)
    await step.read()
    step.require_ended()
    if step.record.state in (DeliveryState.UNKNOWN, DeliveryState.REPEATABLE):
        if step.record.request["server"] != params["server"]:
            raise OperationRefused(
                "INVALID_ARGUMENT", {"reason": "the step went to another connector"}
            )
        receipt = await _found(context, params, step.key)
        event = DeliveryEvent.CONFIRM if receipt else DeliveryEvent.MISS
        await step.move(event, receipt=receipt)
    return step.result()


async def _found(
    context: Any, params: Mapping[str, Any], key: str
) -> dict[str, Any] | None:
    """The receipt that the connector holds for a key; ``None`` when it holds none."""
    from arbora.api.ops.research import FleetCaller

    asked = {"idempotency_key": key}
    answer = await FleetCaller(context).call(
        params["server"], params["tool"], asked, read_only=True
    )
    value = answer.get("value", answer) if isinstance(answer, Mapping) else None
    state = value.get("state") if isinstance(value, Mapping) else None
    if state not in ("applied", "absent"):
        raise unavailable("connector effect status malformed")
    return _receipt(value) if state == "applied" else None


NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        # The engine key-value reservation of the effect key (compare-and-set) is the replay owner.
        "development.delivery.effect": "medulla:KvCas",
        "development.delivery.effect.reconcile": "medulla:KvCas",
    }
)


def operations() -> tuple[Any, ...]:
    module = "arbora.api.ops.development_effects"
    return (
        build_write_op(
            op_id="development.delivery.effect",
            summary="Apply one delivery write to the code host as a governed effect",
            examples=("comment on the delivery's pull request",),
            params=DeliveryEffectParams,
            result=EffectReceipt,
            handler=f"{module}.handle_delivery_effect",
            scope=WRITE_SCOPE,
        ),
        build_write_op(
            op_id="development.delivery.effect.reconcile",
            summary="Read the code host for an uncertain delivery effect and settle its reservation",
            examples=("check whether the uncertain effect was applied",),
            params=ReconcileParams,
            result=EffectReceipt,
            handler=f"{module}.handle_delivery_effect_reconcile",
            scope=WRITE_SCOPE,
        ),
    )


specs = operations

__all__ = [
    "EFFECT_KINDS",
    "NATIVE_IDEMPOTENCY",
    "delivery_effect_key",
    "handle_delivery_effect",
    "handle_delivery_effect_reconcile",
    "operations",
    "specs",
]
