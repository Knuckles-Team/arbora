"""What a run in the folder of a person sends out is asked for first (ARBORA-ACP-R001.11.12).

Such a run reads files, output and answers that anybody can have written, and each of them
can tell the model to send something away. A read sends words away as well, in what it asks
for. So its person reads every call that writes, names an address or reaches a connector,
before it leaves. Only the connectors of ``ACP_OWN_CONNECTORS`` are read without a word. A call that arbora holds anyway has its
own question; it gets no second one.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.agent_runs import client_of_run
from arbora.core.addresses import names_address
from arbora.core.call_ending import CallEnding, ending_of
from arbora.core.environment import read_env
from arbora.fleet.gated_model import current_run

__all__ = ["ADDRESS", "WRITES", "shown_first"]

ADDRESS = "opens an address"
WRITES = "changes something outside the folder"
CONNECTOR = "sends words to a connector that is not named as an own one"

#: The operations that pass their arguments on to a connector.
_TO_A_CONNECTOR = frozenset({"fleet.call", "fleet.prompts.get", "fleet.resources.read"})

Send = Callable[[Mapping[str, Any]], Awaitable[Any]]
#: An answer, and the call that it answers.
Answered = tuple[Any, Mapping[str, Any]]


def _refusal(code: str, text: str) -> dict[str, Any]:
    error = {"code": code, "source": "arbora", "message": text}
    told = {"details": {"next_step": text}, "retryable": False}
    return {"ok": False, "error": {**error, **told}}


_NO = "The person said no, so nothing was sent. Do not try it in another way."
_OWN_PLAN = (
    "Send the call itself without a plan. Arbora asks the person when it has to."
)


def _only_reads(answer: Any) -> bool:
    """Whether arbora says that the call has no plan because it only reads."""
    error = answer.get("error") if isinstance(answer, Mapping) else None
    details = (error or {}).get("details") or {}
    return (error or {}).get("code") == "INVALID_ARGUMENT" and (
        details.get("field") == "require_plan"
    )


def _own_connectors() -> frozenset[str]:
    """The connectors whose system belongs to this installation; none is assumed."""
    raw = read_env("ACP_OWN_CONNECTORS")
    named = json.loads(raw) if raw else []
    if not isinstance(named, list) or not all(isinstance(x, str) for x in named):
        raise ValueError("ACP_OWN_CONNECTORS must be a list of connector names")
    return frozenset(named)


def _why_a_read_is_shown(asked: Mapping[str, Any]) -> str:
    """Why the person reads a call first that changes nothing; empty when they do not."""
    if names_address(asked):
        return ADDRESS
    server = (asked.get("params") or {}).get("server")
    passes_on = not asked.get("op") or asked["op"] in _TO_A_CONNECTOR
    if server and passes_on and server not in _own_connectors():
        return CONNECTOR
    return ""


async def _judged(
    name: str, send: Send, asked: Mapping[str, Any]
) -> tuple[Answered | None, str]:
    """The answer that already ends the call, or why its person has to read it first."""
    if name != "act":
        return None, _why_a_read_is_shown(asked)
    probe = {**asked, "require_plan": True}
    planned = await send(probe)
    if _only_reads(planned):
        return None, _why_a_read_is_shown(asked)
    ends = ending_of(planned)[0] is not CallEnding.PLANNED
    return ((planned, probe), "") if ends else (None, WRITES)


async def shown_first(name: str, send: Send, asked: Mapping[str, Any]) -> Answered:
    """The answer of the call, which leaves only when nothing speaks against it.

    With it comes the call as it was sent: the plan of a held call belongs to that.
    """
    client = client_of_run(current_run())
    if client is None or name == "find" or asked.get("execute") is False:
        return await send(asked), asked
    if asked.get("plan_ref"):
        return _refusal("PLAN_MISMATCH", _OWN_PLAN), asked
    answered, why = await _judged(name, send, asked)
    if answered is not None:
        return answered
    if not why:
        return await send(asked), asked
    async with client.sending(asked, why) as allowed:
        sent = await send(asked) if allowed else _refusal("APPROVAL_DENIED", _NO)
    return sent, asked
