"""What a run in the folder of a person sends out is asked for first (ARBORA-ACP-R001.11.12).

Such a run reads files, output and answers that anybody can have written, and each of them
can tell the model to send something away. A read sends words away as well, in what it asks
for. So its person reads every call that writes or names an address before it leaves, and
every read at a system that is not an own one. A tool that runs commands asks each time. A read there can get a yes for the session,
which counts for this one connector. A call that arbora holds anyway has its own question;
it gets no second one.

After a file with secrets every call of ``act`` counts as one that leaves, because a search, a
program and another agent send its text on without naming a connector. Only an operation that
declares ``stays_inside`` and a call at an own connector do not.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any, NamedTuple

from arbora.agent_runs import client_of_run
from arbora.api.invoke.personal_acts import is_own_act
from arbora.api.ops.registry_factory import served_registry
from arbora.core.addresses import names_address
from arbora.core.call_ending import CallEnding, ending_of
from arbora.core.rights_words import names_rights
from arbora.core.tool_words import (
    named_as_general,
    named_as_spending,
    passes_on,
    runs_code,
)
from arbora.fleet.gated_model import current_run
from arbora.fleet.whose_system import own_hosts, whose_system
from arbora.security.run_tool_subset import AFTER_SECRETS, asking_after_secrets

__all__ = ["ADDRESS", "WRITES", "shown_first"]

ADDRESS = "opens an address"
WRITES = "changes something outside the folder"
RUNS = "runs a command or a program"
CONNECTOR = "sends words to an outside system"

#: The operations that pass their arguments on to a connector.
_TO_A_CONNECTOR = frozenset({"fleet.call", "fleet.prompts.get", "fleet.resources.read"})


class Reason(NamedTuple):
    """Why a person reads a call before it leaves."""

    why: str
    #: The connector whose reads one yes can cover for the session; empty: only this call.
    reads_at: str = ""
    #: The call stays with the person, whatever is switched on.
    stays: bool = False
    #: It goes to a place that is not an own system of the installation.
    leaves: bool = False


NOTHING = Reason("")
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


def _connector_of(asked: Mapping[str, Any]) -> str:
    """The connector that gets the arguments of the call; empty when none does."""
    if asked.get("op") and asked["op"] not in _TO_A_CONNECTOR:
        return ""
    return str((asked.get("params") or {}).get("server") or "")


def _why_a_read_is_shown(asked: Mapping[str, Any]) -> Reason:
    """Why the person reads a call first that changes nothing; empty when they do not."""
    if names_address(asked, own_hosts()):
        return Reason(ADDRESS)
    server = _connector_of(asked)
    return _why_at(server, asked["params"]) if server else NOTHING


def _why_at(server: str, params: Mapping[str, Any]) -> Reason:
    """The same for a read at ``server``; a command can send its words anywhere."""
    if runs_code(str(params.get("tool") or ""), params.get("arguments")):
        return Reason(RUNS)
    mark = whose_system(server)
    return NOTHING if mark.own else Reason(f"{CONNECTOR}: {mark.why}", server)


def _with_facts(asked: Mapping[str, Any], reason: Reason) -> Reason:
    """The reason with what the bypass has to know about the call (ARBORA-OPS-R918.29.5)."""
    op_id, params = str(asked.get("op") or ""), asked.get("params") or {}
    leaves = _leaves(asked) or names_address(asked, own_hosts())
    if op_id not in _TO_A_CONNECTOR:
        # Without the id of an operation arbora picks it later, so nobody knows it here.
        stays = not op_id or is_own_act(op_id)
        return reason._replace(stays=stays, leaves=leaves)
    tool, arguments = str(params.get("tool") or ""), params.get("arguments")
    return reason._replace(stays=_is_a_persons(tool, arguments), leaves=leaves)


def _leaves(asked: Mapping[str, Any]) -> bool:
    """Whether the text of the call can reach something that is not an own system."""
    op_id = str(asked.get("op") or "")
    if op_id in _TO_A_CONNECTOR:
        server = _connector_of(asked)
        return not (server and whose_system(server).own)
    known = served_registry().get(op_id) if op_id else None
    return known is None or not known.stays_inside


def _is_a_persons(tool: str, arguments: Any) -> bool:
    """A tool about rights or money, or one that does whatever its arguments say."""
    return any(
        (
            names_rights(tool, arguments),
            named_as_spending(tool, arguments),
            named_as_general(tool),
            passes_on(tool, arguments),
            runs_code(tool, arguments),
        )
    )


def _why_an_act_that_reads(asked: Mapping[str, Any], after_secrets: bool) -> Reason:
    """The same for a call of ``act`` that turned out to change nothing."""
    reason = _why_a_read_is_shown(asked)
    if reason.why or not (after_secrets and _leaves(asked)):
        return reason
    return Reason(AFTER_SECRETS)


async def _judged(
    name: str, send: Send, asked: Mapping[str, Any], after_secrets: bool
) -> tuple[Answered | None, Reason]:
    """The answer that already ends the call, or why its person has to read it first."""
    if name != "act":
        return None, _why_a_read_is_shown(asked)
    probe = {**asked, "require_plan": True}
    planned = await send(probe)
    if _only_reads(planned):
        return None, _why_an_act_that_reads(asked, after_secrets)
    ends = ending_of(planned)[0] is not CallEnding.PLANNED
    reason = _why_a_change_is_shown(asked, after_secrets)
    return ((planned, probe), NOTHING) if ends else (None, reason)


def _why_a_change_is_shown(asked: Mapping[str, Any], after_secrets: bool) -> Reason:
    return Reason(AFTER_SECRETS if _starts(asked, after_secrets) else WRITES)


def _starts(asked: Mapping[str, Any], after_secrets: bool) -> bool:
    """Whether an agent, a program or an operation starts that can send on what was read."""
    return after_secrets and not _connector_of(asked) and _leaves(asked)


async def shown_first(name: str, send: Send, asked: Mapping[str, Any]) -> Answered:
    """The answer of the call, which leaves only when nothing speaks against it.

    With it comes the call as it was sent: the plan of a held call belongs to that.
    """
    client = client_of_run(current_run())
    if client is None or name == "find" or asked.get("execute") is False:
        return await send(asked), asked
    if asked.get("plan_ref"):
        return _refusal("PLAN_MISMATCH", _OWN_PLAN), asked
    with asking_after_secrets(_starts(asked, client.after_secrets)):
        return await _shown(client, name, send, asked)


async def _shown(
    client: Any, name: str, send: Send, asked: Mapping[str, Any]
) -> Answered:
    """The same for a call that a person may have to read."""
    answered, reason = await _judged(name, send, asked, client.after_secrets)
    if answered is not None:
        return answered
    if not reason.why:
        return await send(asked), asked
    async with client.sending(asked, _with_facts(asked, reason)) as allowed:
        sent = await send(asked) if allowed else _refusal("APPROVAL_DENIED", _NO)
    return sent, asked
