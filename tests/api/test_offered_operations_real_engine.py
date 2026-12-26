"""Every operation that arbora offers answers on a real engine (ARBORA-OPS-R931).

The registry is the list. Each operation is called once with its own example, over plain
HTTP, or over MCP when it is served there alone. An operation that needs a confirmation
answers with a preview; with a plan it is then confirmed, so that its handler runs.

A fault is an internal error, an end that nobody knows, a missing part of arbora, a refusal
without a reason, and a refusal that names no way out. The engine is sound here, so nothing
ends unknown. A refusal that names its reason, such as a record that does not exist, is an
answer. No operation is excepted: one that can not work yet is not offered, and its handler
names the row. An operation that a person confirms on the console is counted apart: its
handler did not run here, so it is neither proven nor a fault. The arbora under test
starts by itself, and the test binds nothing for it.

The walk runs as arbora's own identity, as a separate person with the basic role and as a
separate administrator, who holds the rights and the grants that the setup gives. Arbora's
own identity alone proves little: what only it may do fails for people. What a caller is
offered must not fail for a right that this caller can never hold (ARBORA-OPS-R931.3).
tests/deployment/test_fresh_installation_real_engine.py makes the same walk as the one
person of an installation without sign-in.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from pathlib import Path
from types import MappingProxyType
from typing import Any

import httpx
import pytest
from fastmcp import Client

from arbora.api.mcp.examples import example_params
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Confirm, Effect, Surface
from arbora.security.role_rights import ADMINISTRATOR, PERSON, role_rights
from arbora.security.scope_registry import scope_classes
from tests.test_real_boot import ADMINISTRATORS, _as_process, _booted_stack

pytestmark = [pytest.mark.real_boot, pytest.mark.timeout(2400)]

#: Answers that say nobody serves the operation, or that it was never asked.
_UNKNOWN = frozenset(
    {"UNKNOWN_OP", "UNKNOWN_METHOD", "METHOD_NOT_YET_SERVED", "UNAUTHENTICATED"}
)
#: Answers that must say which part is missing or why. A mismatch without a reason means
#: that the operation did not take its own plan.
_MUST_EXPLAIN = frozenset(
    {"UNAVAILABLE", "ENGINE_UNAVAILABLE", "INTERNAL", "PLAN_MISMATCH"}
)
#: Ends that a sound arbora on a sound engine never has.
_BROKEN = frozenset({"INTERNAL", "INDETERMINATE"})
#: Answers that say only that something is missing: they must name what brings it.
_MISSING = frozenset(
    {
        "UNAVAILABLE",
        "ENGINE_UNAVAILABLE",
        "AUTHORITY_UNAVAILABLE",
        "CAPABILITY_UNAVAILABLE",
    }
)
_WAYS_OUT = ("fix", "next_step", "reason_code", "retry_after_ms")
#: Refusals of the engine whose name alone does not say what is wrong.
_VAGUE = ("ACCESS_DENIED", "INVALID_ARGUMENT", "POLICY_DENIED", "CONFLICT", "INTERNAL")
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


#: A generated operation with several variants. Its example is one that asks for a right of
#: arbora itself, the others do not; the caller is told which right it is.
_ONE_VARIANT = MappingProxyType({"eg.graph.PolicyEvolution": "admin:policy-capability"})


def _error(reply: httpx.Response) -> dict[str, Any]:
    error = reply.json().get("error")
    return error if isinstance(error, dict) else {}


def _unexplained(code: str, details: dict[str, Any]) -> bool:
    """Whether the answer hides which part is missing or why."""
    named = details.get("reason") or details.get("reason_code")
    return code in _MUST_EXPLAIN and not named


def _without_a_way_out(code: str, details: dict[str, Any]) -> bool:
    """Whether something is missing and the caller does not read what brings it."""
    return code in _MISSING and not any(details.get(way) for way in _WAYS_OUT)


def _hidden_reasons(log: str) -> set[str]:
    """Refusals of the engine that said neither to the caller nor to the log why."""
    return {
        line
        for line in log.splitlines()
        if "the engine named no reason" in line and any(c in line for c in _VAGUE)
    }


def _not_served(code: str, text: str) -> bool:
    return code in _UNKNOWN or any(words in text for words in _NOT_BUILT)


def _is_fault(code: str, details: dict[str, Any], text: str) -> bool:
    faults = (
        code in _BROKEN,
        _not_served(code, text),
        _unexplained(code, details),
        _without_a_way_out(code, details),
    )
    return any(faults)


def _refusal_fault(error: dict[str, Any]) -> str:
    """Why this refusal is a fault of arbora, or an empty text."""
    code, details = str(error.get("code") or ""), error.get("details") or {}
    if details.get("spec_row"):
        return f"{code}: waits on {details['spec_row']}"
    text = json.dumps(details).replace("_", " ")
    return f"{code}: {text}" if _is_fault(code, details, text) else ""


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
        # An answer may hold the plan of somebody's request; only a refusal is a preview.
        return _error(reply).get("details", {}).get("plan_ref")
    return None


class _Caller:
    """Calls the operations of one started arbora as its signed-in person."""

    def __init__(self, client: httpx.AsyncClient, tools: Any) -> None:
        self._client = client
        self._tools = tools
        self._slots = asyncio.Semaphore(4)
        self.answers: dict[str, dict[str, Any]] = {}

    async def _post(
        self, op: Any, headers: dict[str, str], **more: Any
    ) -> httpx.Response:
        return await self._client.post(
            f"/api/v1/ops/{op.id}", json={**example_params(op), **more}, headers=headers
        )

    def _door(self, op: Any) -> Any:
        return self._call if Surface.HTTP in op.surfaces else self._call_tool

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

    async def _call_tool(self, op: Any) -> httpx.Response:
        """The same call as a client of MCP sends it, with its answer in the same form."""
        call = {
            "op": op.id,
            "params": example_params(op),
            "idempotency_key": uuid.uuid4().hex,
        }
        told = await self._tools.call_tool(op.verb.value, call, raise_on_error=False)
        answer = told.structured_content
        if plan := ((answer or {}).get("meta") or {}).get("plan"):
            confirmed = {**call, "plan_ref": plan["plan_ref"], "execute": True}
            told = await self._tools.call_tool(
                op.verb.value, confirmed, raise_on_error=False
            )
            answer = told.structured_content
        # A refusal that is no answer of an operation stays readable, and is a fault.
        return httpx.Response(200, json=answer or {"error": {"code": "INTERNAL"}})

    async def ask(self, op: Any) -> None:
        async with self._slots:
            try:
                reply = await self._door(op)(op)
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
    async with (
        httpx.AsyncClient(
            base_url=stack["base_url"],
            headers=headers,
            timeout=60,
            # A connection that lay idle may close under the next call, before it is read.
            limits=httpx.Limits(max_keepalive_connections=0),
        ) as client,
        Client(f"{stack['base_url']}/mcp", auth=stack["token"]) as tools,
    ):
        caller = _Caller(client, tools)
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


def _let_in(answers: dict[str, dict[str, Any]]) -> bool:
    """Whether the engine knows this caller: a walk of refusals alone proves nothing."""
    return '"ok":true' in answers["eg.graph.GetNodesByLabel"]["body"]


def _failed(answers: dict[str, dict[str, Any]]) -> dict[str, str]:
    return {op: a["fault"] for op, a in answers.items() if a["fault"]}


def _never_allowed(
    ops: list[Any], answers: dict[str, dict[str, Any]], who: str
) -> dict[str, str]:
    """What this person is offered and the engine never lets them do."""
    rights = set(role_rights(ops, scope_classes()).get(who, ()))
    offered = [o.id for o in ops if o.principals.admits("human") and o.scopes <= rights]
    lacking = [op for op in offered if _lacks_a_right(op, answers[op]["body"])]
    return {
        op: f"offered, never allowed: {answers[op]['body'][:300]}" for op in lacking
    }


def _lacks_a_right(op_id: str, body: str) -> bool:
    known = f'"missing_scopes":["{_ONE_VARIANT.get(op_id)}"]'
    refused = '"SCOPE_REQUIRED"' in body or "needs_an_admin_grant" in body
    return refused and known not in body


def _tokens(stack: dict[str, Any], ops: list[Any]) -> dict[str, str]:
    """A token for arbora's own identity, the basic role and an administrator."""
    rights = role_rights(ops, scope_classes())
    return {
        "arbora": _as_process(stack)["token"],
        **{
            role: stack["mint"](
                f"a-{role}",
                roles=(*groups, *rights[role]),
                session_ref=uuid.uuid4().hex,
            )
            for role, groups in ((PERSON, ()), (ADMINISTRATOR, (ADMINISTRATORS,)))
        },
    }


def _report(stack: dict[str, Any], who: str, answers: dict[str, Any]) -> None:
    """Keep the answers and both logs beside the run, when the caller names a file."""
    if name := os.environ.get("PROBE_OUT"):
        file, root = Path(name), stack["diagnostics"].root
        kept = json.loads(file.read_text()) if who != "arbora" else {}
        logs = {log: (root / log).read_text() for log in ("arbora.log", "eg.log")}
        file.write_text(json.dumps({**kept, who: answers, **logs}))


def _walk(stack: dict[str, Any], ops: list[Any], who: str) -> dict[str, str]:
    """The faults that this caller meets, by ``caller operation``."""
    # The token is made just before the walk, because it ends after five minutes.
    token = _tokens(stack, ops)[who]
    answers = asyncio.run(_ask_all({**stack, "token": token}, ops))
    _report(stack, who, answers)
    assert answers.keys() == {op.id for op in ops}
    assert _let_in(answers), who
    _only_console_operations_wait(ops, answers)
    faults = _never_allowed(ops, answers, who) | _failed(answers)
    return {f"{who} {op}": fault for op, fault in faults.items()}


@pytest.mark.spec("ARBORA-OPS-R931", "ARBORA-OPS-R931.3")
def test_every_offered_operation_answers_on_a_real_engine() -> None:
    ops = list(get_registry())
    assert len(ops) > 1000
    roles = tuple(sorted({scope for op in ops for scope in op.scopes}))
    with _booted_stack(extra_token_roles=roles) as stack:
        faults = _walk(stack, ops, "arbora")
        faults |= _walk(stack, ops, PERSON) | _walk(stack, ops, ADMINISTRATOR)
        hidden = _hidden_reasons(Path(stack["log_path"]).read_text())
    assert (faults, hidden) == ({}, set())
