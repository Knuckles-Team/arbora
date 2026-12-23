"""Every operation that arbora offers answers on a real engine (ARBORA-OPS-R931).

The registry is the list. Each operation is called once with its own example. An
operation that needs a confirmation answers with a preview; with a plan it is then
confirmed, so that its handler runs. A missing part, an unnamed reason and an internal
error are faults. A refusal that names its reason, such as a record that does not exist,
is an answer. An operation that a person confirms on the console is counted apart: its
handler did not run here, so it is neither proven nor a fault. The arbora under test starts by itself, and the test binds nothing for it.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest

from arbora.api.mcp.examples import example_params
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Confirm, Effect, Surface
from tests.test_real_boot import _booted_stack

pytestmark = [pytest.mark.real_boot, pytest.mark.timeout(2400)]

#: Answers that say nobody serves the operation.
_UNKNOWN = frozenset({"UNKNOWN_OP", "UNKNOWN_METHOD", "METHOD_NOT_YET_SERVED"})
#: Answers that must say which part is missing or why. A mismatch without a reason means
#: that the operation did not take its own plan.
_MUST_EXPLAIN = frozenset(
    {"UNAVAILABLE", "ENGINE_UNAVAILABLE", "INTERNAL", "PLAN_MISMATCH"}
)
#: Words of a part that the start of arbora itself should have built.
_NOT_BUILT = (
    "not composed",
    "not bound",
    "no schema boundaries",
    "result malformed",
    "authority unavailable",
    "invalid effect authority",
    "plan lease unavailable",
)


def _error(reply: httpx.Response) -> dict[str, Any]:
    error = reply.json().get("error")
    return error if isinstance(error, dict) else {}


def _unexplained(code: str, details: dict[str, Any]) -> bool:
    """Whether the answer hides which part is missing or why."""
    named = details.get("reason") or details.get("reason_code")
    return code == "INTERNAL" or (code in _MUST_EXPLAIN and not named)


def _not_served(code: str, text: str) -> bool:
    return code in _UNKNOWN or any(words in text for words in _NOT_BUILT)


def _refusal_fault(error: dict[str, Any]) -> str:
    """Why this refusal is a fault of arbora, or an empty text."""
    code, details = str(error.get("code") or ""), error.get("details") or {}
    if details.get("spec_row"):
        return f"{code}: waits on {details['spec_row']}"
    text = json.dumps(details).replace("_", " ")
    fault = _not_served(code, text) or _unexplained(code, details)
    return f"{code}: {text}" if fault else ""


def _fault(reply: httpx.Response) -> str:
    """Why this answer is a fault of arbora, or an empty text."""
    if reply.status_code == httpx.codes.TOO_MANY_REQUESTS:
        return "a limit of the caller hides the answer"
    try:
        return _refusal_fault(_error(reply))
    except ValueError:
        return f"HTTP {reply.status_code} without a JSON answer"


def _plan_to_confirm(op: Any, reply: httpx.Response) -> str | None:
    """The plan of a preview that the caller itself may confirm."""
    if "plan_ref" in reply.text and op.confirm in {Confirm.PLAN, Confirm.NONE}:
        return _error(reply)["details"]["plan_ref"]
    return None


class _Caller:
    """Calls the operations of one started arbora as its signed-in person."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client
        self._slots = asyncio.Semaphore(4)
        self.answers: dict[str, dict[str, Any]] = {}

    async def _post(
        self, op: Any, headers: dict[str, str], **more: Any
    ) -> httpx.Response:
        return await self._client.post(
            f"/api/v1/ops/{op.id}", json={**example_params(op), **more}, headers=headers
        )

    async def _call(self, op: Any) -> httpx.Response:
        headers = {"Idempotency-Key": uuid.uuid4().hex}
        asked: dict[str, bool] = {}
        reply = await self._post(op, headers)
        if "preview_with_require_plan" in reply.text:
            # The caller's rule asks for a confirmation that the operation itself does not.
            asked["require_plan"] = True
            reply = await self._post(op, headers, **asked)
        plan_ref = _plan_to_confirm(op, reply)
        if plan_ref is None:
            return reply
        confirmed = {**headers, "Arbora-Plan-Ref": plan_ref}
        return await self._post(op, confirmed, **asked)

    async def ask(self, op: Any) -> None:
        async with self._slots:
            try:
                reply = await self._call(op)
                answer = {
                    "fault": _fault(reply),
                    "needs_confirmation": '"STEP_UP_REQUIRED"' in reply.text,
                    "body": reply.text[:600],
                }
            except httpx.TransportError as broken:
                answer = {"fault": f"no answer: {type(broken).__name__}", "body": ""}
        self.answers[op.id] = answer


async def _ask_all(stack: dict[str, Any], ops: list[Any]) -> dict[str, dict[str, Any]]:
    headers = {"Authorization": f"Bearer {stack['token']}"}
    async with httpx.AsyncClient(
        base_url=stack["base_url"],
        headers=headers,
        timeout=60,
        # A connection that lay idle may close under the next call, before it is read.
        limits=httpx.Limits(max_keepalive_connections=0),
    ) as client:
        caller = _Caller(client)
        for effects in (
            {Effect.READ},
            {Effect.WRITE},
            {Effect.DESTRUCTIVE, Effect.ADMIN},
        ):
            await asyncio.gather(
                *(caller.ask(op) for op in ops if op.effect in effects)
            )
    return caller.answers


def _only_console_operations_wait(
    ops: list[Any], answers: dict[str, dict[str, Any]]
) -> None:
    """Name what waits for a fresh confirmation; nothing else may answer so."""
    waiting = {op_id for op_id, a in answers.items() if a.get("needs_confirmation")}
    print("needs a fresh confirmation:", *sorted(waiting))
    assert waiting <= {op.id for op in ops if op.confirm is Confirm.CONSOLE}


@pytest.mark.spec("ARBORA-OPS-R931")
def test_every_offered_operation_answers_on_a_real_engine() -> None:
    ops = [op for op in get_registry() if Surface.HTTP in op.surfaces]
    assert len(ops) > 1000
    roles = tuple(sorted({scope for op in ops for scope in op.scopes}))
    with _booted_stack(extra_token_roles=roles) as stack:
        answers = asyncio.run(_ask_all(stack, ops))
        if report := os.environ.get("PROBE_OUT"):
            root = stack["diagnostics"].root
            logs = {
                name: (root / name).read_text() for name in ("arbora.log", "eg.log")
            }
            Path(report).write_text(json.dumps({"answers": answers, **logs}))
    assert answers.keys() == {op.id for op in ops}
    _only_console_operations_wait(ops, answers)
    assert {op_id: a["fault"] for op_id, a in answers.items() if a["fault"]} == {}
