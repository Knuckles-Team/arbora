"""Operations that a person carries out on their own page (ARBORA-OPS-R918.27).

With these somebody approves something, or changes which servers and tools arbora trusts. A
call counts only as the outermost operation of an HTTP request whose own token names an
approval client, or with a fresh second factor. Without sign-in the request has to come from
arbora's own page on the same computer. An agent that works under the person's login
can not make one, neither directly nor through another operation.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from arbora.access.approval_clients import approval_clients, way_refusal
from arbora.access.approval_decision import Way
from arbora.api.invoke.action_class import CALLED_TOOL_OPERATION
from arbora.api.invoke.personal_acts import is_personal
from arbora.api.invoke.steps import CHAT, LOCAL_PAGE, AnonymousCaller
from arbora.run_origin import in_agent_run
from arbora.security.operation_result import OpError

__all__ = [
    "DECISION_OPERATION",
    "attended_refusal",
    "approval_factor",
    "own_factor",
    "person_asked",
    "person_confirms",
    "person_decides",
    "with_own_client",
]

#: The approval check judges the client of a decision itself; a denial needs none.
DECISION_OPERATION = "approvals.decide"
#: The reads say whether the caller could decide here, so they judge the way as well.
_ABOUT_DECISIONS = frozenset({DECISION_OPERATION, "approvals.get", "approvals.list"})
#: Operations whose caller gets a connector's answer directly, or no value of it at all:
#: ``secrets.sync`` copies between stores and answers with names only.
_DIRECT = frozenset({CALLED_TOOL_OPERATION, "secrets.sync"})
#: What a person does without a second word (ARBORA-OPS-R867.11), by exact name: start an
#: agent or go on with their chat, stop their own run, and save their own settings or their own memory. A value
#: names the argument that has to say so. It approves nothing, and nobody else's data changes.
PERSON_ASKS: Mapping[str, tuple[str, str] | None] = MappingProxyType(
    {
        "agents.run": None,
        # A stop of all agents only ends work, and it must not wait for a second word.
        "agents.autonomy.stop": None,
        # It finds the caller's own runs only.
        "agents.tasks.cancel": None,
        "memories.correct": None,
        "memories.keep": None,
        "memories.switch": None,
        "memory.write": ("scope", "principal"),
        "preferences.set": None,
    }
)

_LOCAL_PAGE = MappingProxyType(
    {
        "reason": "local_page_required",
        "next_step": "do this on arbora's own page on this computer",
    }
)


def _judges_the_way(op_id: str, params: Any) -> bool:
    return op_id in _ABOUT_DECISIONS or is_personal(op_id, params)


def _is_direct(op_id: str, caller: Any) -> bool:
    """A delegated caller is an agent, also when it runs in another process."""
    return op_id in _DIRECT and not caller.delegated


def _is_asked_by_person(op_id: str, caller: Any, clients: frozenset[str]) -> bool:
    return op_id in PERSON_ASKS and _is_person(caller) and _own_door(caller, clients)


def _is_in_person(caller: Any, clients: frozenset[str]) -> bool:
    signed_in = not isinstance(caller, AnonymousCaller)
    return signed_in and _is_person(caller) and _own_door(caller, clients)


def with_own_client(
    op_id: str,
    params: Any,
    caller: Any,
    *,
    nested: bool,
    clients: frozenset[str] = frozenset(),
) -> Any:
    """``caller`` as this operation may see it.

    Only the operation that the caller asked for keeps the client and the word that it is
    the caller's own request, and only where a person approves something or changes trust.
    Nothing inside another operation or an agent run keeps either. ``clients`` are the
    programs in which a person writes the message.
    """
    if caller is None:
        return caller
    asked = caller.own_request and not nested and not in_agent_run()
    facts: dict[str, Any] = {"direct": False, "by_person": False, "confirmation": None}
    facts |= {"local_way": "", "in_person": False}
    facts["host_record"] = all((caller.host_record, not nested))
    if asked:
        facts["local_way"] = caller.local_way
        facts["confirmation"] = caller.confirmation
        facts["direct"] = _is_direct(op_id, caller)
        facts["by_person"] = _is_asked_by_person(op_id, caller, clients)
        facts["in_person"] = _is_in_person(caller, clients)
    if not (asked and _judges_the_way(op_id, params)):
        facts |= {"own_request": False, "client": "", "admission": ""}
    return replace(caller, **facts)


def own_factor(caller: Any) -> int | None:
    """When the person confirmed this plan or entered a second factor, in their own request."""
    given = getattr(caller, "confirmation", None)
    return _session_factor(caller) if given is None else int(given.at_ms)


def approval_factor(caller: Any, approval_id: str, *, money: bool) -> int | None:
    """The same for a decision about ``approval_id`` (ARBORA-OPS-R918.12.3).

    A sign-in for one approval counts for no other one, and one for a held plan for none.
    For ``money`` it counts only when the provider proved a second factor
    (ARBORA-OPS-R918.12.4).
    """
    given = getattr(caller, "confirmation", None)
    if given is None:
        return _session_factor(caller)
    strong = given.second_factor or not money
    counts = given.approval_id == approval_id and strong
    return int(given.at_ms) if counts else _session_factor(caller)


def _session_factor(caller: Any) -> int | None:
    """When the person entered a second factor, for their own request in a session only."""
    if caller.credential_kind == "session" and caller.own_request:
        return caller.mfa_at_ms
    return None


def _local_refusal(caller: AnonymousCaller) -> OpError | None:
    """Without sign-in the person asks on arbora's own page; the secret is not enough.

    Every program that the person starts can read the secret, an agent as well.
    """
    if caller.own_request and caller.admission == LOCAL_PAGE:
        return None
    return OpError("POLICY_DENIED", _LOCAL_PAGE)


def attended_refusal(
    op_id: str, params: Any, caller: Any, config: Any
) -> OpError | None:
    """Why ``caller`` may not carry out a personal act, or ``None``."""
    if not is_personal(op_id, params):
        return None
    return _person_refusal(caller, config)


def person_decides(op_id: str, caller: Any, config: Any) -> bool:
    """Whether a person decides about an approval here, in their own request.

    Then the person is the confirmation that the engine asks for before the system acts by
    itself. The approval check judges them and their client again afterwards.
    """
    if op_id != DECISION_OPERATION or not (caller.own_request and _is_person(caller)):
        return False
    return _person_refusal(caller, config) is None


def person_asked(op_id: str, arguments: Any, caller: Any) -> bool:
    """Whether a person asked for exactly this in their own request.

    Then asking is the confirmation that the engine wants before the system acts by itself.
    """
    if op_id not in PERSON_ASKS or caller.by_person is not True:
        return False
    own = PERSON_ASKS[op_id]
    return own is None or arguments.get(own[0]) == own[1]


def person_confirms(op_id: str, arguments: Any, caller: Any, config: Any) -> bool:
    """Whether the person's own request is the confirmation already."""
    return person_decides(op_id, caller, config) or person_asked(
        op_id, arguments, caller
    )


def _by_a_person(caller: Any, clients: frozenset[str]) -> bool:
    return caller.admission == CHAT or caller.client in clients


def _own_door(caller: Any, clients: frozenset[str]) -> bool:
    """Whether the call came through a program in which a person writes the message.

    Every fact comes from the door, none from the request: the signed client of the token,
    the check of a request without sign-in, and the linked chat of a person. The MCP door
    sets none, because a model writes the calls there.
    """
    if isinstance(caller, AnonymousCaller):
        return bool(caller.admission)
    return _by_a_person(caller, clients)


def _is_person(caller: Any) -> bool:
    """A human who acts themselves; without sign-in arbora's own page stands for one."""
    if isinstance(caller, AnonymousCaller):
        return True
    return caller.principal_kind == "human" and not caller.delegated


def _person_refusal(caller: Any, config: Any) -> OpError | None:
    """Why this way does not count as a person's own act, or ``None``."""
    if isinstance(caller, AnonymousCaller):
        return _local_refusal(caller)
    fresh = Way(mfa_at_ms=own_factor(caller)).fresh(int(time.time() * 1000))
    refusal = way_refusal(approval_clients(config), caller.client, fresh=fresh)
    return None if refusal is None else OpError("POLICY_DENIED", refusal.details())
