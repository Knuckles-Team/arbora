"""Effect classification for governed fleet calls.

The caller supplies an exact child descriptor from the admitted catalog. This
module does not dispatch a child call: the invoke pipeline must classify and
confirm the effect before any child can be reached.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, fields, replace
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NoReturn

from arbora.access.call_words import (
    NOTHING_SAID,
    Declared,
    learn_answer,
    learn_call,
    plain_answer,
)
from arbora.access.fixed_values import FixedValues, fixed_values
from arbora.api.domain.fleet.approval_meta import approval_kwargs
from arbora.api.domain.fleet.approval_scope import ApprovalScope, scope_or_plain
from arbora.api.domain.fleet.call_class import CallClass
from arbora.api.domain.fleet.effect_by_call import unapproved_call
from arbora.api.errors import FleetRefusal, fleet_detail
from arbora.api.registry import Confirm, Effect, Executor, PrincipalRule
from arbora.core.call_texts import beside_the_loop
from arbora.core.claims import claim_values
from arbora.core.connector_calls import (
    bound_release,
    bound_tool,
    mark_connector_call,
)
from arbora.core.fleet_errors import FleetScopeRequired, ToolNotCallable
from arbora.ecosystem.nearest import nearest
from arbora.ecosystem.unknown_names import argument_fault
from arbora.fleet.asked_calls import UNLISTED, AskedCalls, shown_target
from arbora.fleet.by_call_trust import ByCallTrust, trace_effect
from arbora.fleet.catalog_items import definition_digest
from arbora.fleet.confirming_tools import ConfirmingTools
from arbora.fleet.listed_servers import holds_secrets, unregistered_payment_servers
from arbora.fleet.own_approval import (
    argument_names,
    declares_confirm,
    unknown_claim,
)
from arbora.fleet.release_proof import EFFECT_ORDER, proven_evidence, states_more
from arbora.fleet.server_class import policy_for
from arbora.fleet.source_access import SourceAccess
from arbora.fleet.unsent import Unsent, unsent
from arbora.security.anonymous import admitted_actor
from arbora.security.person_reading import require_present_rights

if TYPE_CHECKING:
    from arbora.api.invoke import FleetCallDecision

logger = logging.getLogger(__name__)

_CHILD_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,127}\Z")


NativeDispatchFence = Callable[[str, str, Any, bool], None]
_NATIVE_DISPATCH: ContextVar[NativeDispatchFence | None] = ContextVar(
    "arbora_native_fleet_dispatch", default=None
)


_MISSING_PROMPT_ARGUMENTS = re.compile(
    r"[Mm]issing required arguments?:\s*\{([^}]{0,2000})\}"
)


def _argument_names(text: str) -> list[str]:
    names = (part.strip().strip("'\"") for part in text.split(","))
    return sorted(
        {name for name in names if re.fullmatch(r"[A-Za-z_][\w.-]{0,127}", name)}
    )


def _require_prompt_arguments(item: Any, supplied: Mapping[str, Any]) -> None:
    """Refuse a prompt call that omits an argument the prompt declares required.

    ARBORA-OPS-R009.4 (gap G10): the refusal names the missing arguments, and
    nothing is sent to the child.
    """
    from arbora.api.invoke.pipeline import OperationRefused

    schema = getattr(item, "schema", None) or {}
    required = schema.get("required") if isinstance(schema, Mapping) else None
    declared = [str(name) for name in required or () if isinstance(name, str)]
    missing = sorted(name for name in declared if name not in supplied)
    if missing:
        raise OperationRefused(
            "INVALID_ARGUMENT",
            {"reason": "the prompt needs these arguments", "missing": missing},
        )


def _with_listed_details(rendered: Any, details: Mapping[str, Any] | None) -> Any:
    """Add the prompt's listed title, arguments and role ``_meta`` (R076).

    A connector carries a prompt's role, goal, topic, tone, style and agent
    definition in its ``prompts/list`` ``_meta``; the rendered result alone
    holds only the directive. Rendered ``_meta`` keys win over listed ones.
    """
    if not isinstance(rendered, dict) or not details:
        return rendered
    merged = {**{k: v for k, v in details.items() if k != "_meta"}, **rendered}
    listed_meta = details.get("_meta")
    if isinstance(listed_meta, Mapping):
        merged["_meta"] = {**listed_meta, **(rendered.get("_meta") or {})}
    return merged


def _prompt_refusal(exc: Exception, server: str, name: str) -> Exception:
    """The typed refusal for a child's failure to render one prompt.

    A child that reports missing arguments (FastMCP answers them as an internal
    error) is ``INVALID_ARGUMENT`` naming them. A refusal that is already typed
    passes through. Any other child error is the child's own ``CHILD_REFUSED``
    with its redacted detail, never ``INTERNAL``.
    """
    from arbora.api.errors import EngineRefusal
    from arbora.api.invoke.pipeline import OperationRefused
    from arbora.fleet.child_resilience import MCPError, is_transient_child_death

    if isinstance(exc, (OperationRefused, FleetRefusal, EngineRefusal)):
        return exc
    if not isinstance(exc, MCPError) or is_transient_child_death(exc):
        return exc
    text = str(getattr(getattr(exc, "error", None), "message", "") or exc)
    found = _MISSING_PROMPT_ARGUMENTS.search(text)
    if found is not None:
        missing = _argument_names(found.group(1))
        if missing:
            return OperationRefused(
                "INVALID_ARGUMENT",
                {"reason": "the prompt needs these arguments", "missing": missing},
            )
    return FleetRefusal(
        code="CHILD_REFUSED", server=server, tool=name, detail=fleet_detail(text)
    )


@contextmanager
def native_dispatch_scope(fence: NativeDispatchFence) -> Iterator[None]:
    """Carry the existing session owner's grant only for this native invocation."""
    token = _NATIVE_DISPATCH.set(fence)
    try:
        yield
    finally:
        _NATIVE_DISPATCH.reset(token)


def commit_native_dispatch(server: str, tool: str, caller: Any) -> None:
    fence = _NATIVE_DISPATCH.get()
    if fence is not None:
        fence(server, tool, caller, True)


def check_native_transport(server: str, tool: str) -> None:
    """Recheck after transport setup awaits, immediately before the MCP request."""
    fence = _NATIVE_DISPATCH.get()
    if fence is not None:
        fence(server, tool, None, False)


#: Names what changed since the running call was admitted; empty when nothing did.
AdmissionCheck = Callable[[], Awaitable[str]]
_ADMISSION: ContextVar[AdmissionCheck | None] = ContextVar(
    "arbora_fleet_admission", default=None
)


#: The effect that the running call may have at most.
_AGREED: ContextVar[Effect | None] = ContextVar("arbora_fleet_agreed", default=None)


async def changed_since_admission(server: str = "", tool: Any = None) -> str:
    """What changed for the server of this call since it was admitted (R101.26).

    The session of a slow server opens for seconds. The call goes on only when all that
    its admission rested on is the same; changes of other servers do not matter. ``tool``
    is the tool as the open session has just listed it (ARBORA-FLEET-R101.52).
    """
    return await _changed_facts() or _states_more_now(server, tool)


async def _changed_facts() -> str:
    check = _ADMISSION.get()
    return await check() if check is not None else ""


def _states_more_now(server: str, tool: Any) -> str:
    agreed = _AGREED.get()
    more = states_more(server, tool, agreed.value) if agreed and tool else ""
    return f"the connector declares now that it is {more}" if more else ""


async def require_admission(server: str) -> None:
    """Refuse a request when what it was admitted on has changed; ask at each send."""
    if changed := await changed_since_admission():
        _refuse_changed(server, changed)


def _with_present_rights(caller: Any, check: AdmissionCheck) -> AdmissionCheck:
    """``check``, after the question whether the person still holds their rights.

    A call can wait for a free place of its server and for the server's start.
    """

    async def both() -> str:
        try:
            await require_present_rights(getattr(caller, "session", None))
        except PermissionError:
            return "the rights of the caller"
        return await check()

    return both


@contextmanager
def _asked_at_each_read(ops: Any, caller: Any, *item: Any) -> Iterator[None]:
    """The transport asks for this prompt or resource again directly before each read."""

    async def check() -> str:
        shown = await ops.still_shown(caller, *item)
        return "" if shown else "it is no longer served"

    token = _ADMISSION.set(_with_present_rights(caller, check))
    try:
        yield
    finally:
        _ADMISSION.reset(token)


def _child_error_code(result: Any) -> str:
    """Read only a structured child code; never infer one from free text."""

    structured = getattr(
        result, "structured_content", getattr(result, "structuredContent", None)
    )
    if not isinstance(structured, Mapping):
        return "CHILD_REFUSED"
    error = structured.get("error")
    typed = error if isinstance(error, Mapping) else structured
    code = typed.get("code")
    return (
        code
        if isinstance(code, str) and _CHILD_CODE.fullmatch(code)
        else "CHILD_REFUSED"
    )


def _child_error_text(result: Any) -> str | None:
    """The child's own error text: the structured message, else its text content."""

    structured = getattr(
        result, "structured_content", getattr(result, "structuredContent", None)
    )
    if isinstance(structured, Mapping):
        error = structured.get("error")
        typed = error if isinstance(error, Mapping) else structured
        message = typed.get("message")
        if isinstance(message, str) and message.strip():
            return message
    for part in getattr(result, "content", None) or ():
        text = getattr(part, "text", None)
        if isinstance(text, str) and text.strip():
            return text
    return None


def _hint(annotations: Any, snake: str, camel: str) -> bool | None:
    if isinstance(annotations, Mapping):
        value = annotations.get(camel, annotations.get(snake))
    else:
        value = getattr(annotations, snake, getattr(annotations, camel, None))
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ValueError("invalid child tool annotation")
    return value


def _undeclared_or_write(annotations: Any) -> Effect:
    """A write only when the tool says that it destroys nothing."""
    declared = _hint(annotations, "destructive_hint", "destructiveHint")
    return Effect.WRITE if declared is False else Effect.DESTRUCTIVE


def annotation_effect(
    annotations: Any, *, override: str | None = None, confirming: bool = False
) -> tuple[Effect, Confirm, PrincipalRule]:
    """Classify a child call conservatively, before invoke's effect gate.

    Manifest overrides are only admitted from the trusted child catalog, not
    from request parameters. A tool that does not say whether it is destructive counts
    as destructive (ARBORA-OPS-R867.4), which is also the protocol's default for the hint.
    A tool that asks for a confirmation is never less than destructive, whatever else is
    said about it (ARBORA-FLEET-R077.1).
    """
    if override is not None:
        if override not in {"read", "write", "destructive", "admin"}:
            raise ValueError("invalid fleet effect override")
        effect = Effect(override)
    elif _hint(annotations, "destructive_hint", "destructiveHint") is True:
        effect = Effect.DESTRUCTIVE
    elif _hint(annotations, "read_only_hint", "readOnlyHint") is True:
        effect = Effect.READ
    else:
        effect = _undeclared_or_write(annotations)
    if confirming:
        effect = max(effect, Effect.DESTRUCTIVE, key=_order)
    confirm = {
        Effect.READ: Confirm.NONE,
        Effect.WRITE: Confirm.NONE,
        Effect.DESTRUCTIVE: Confirm.PLAN,
        Effect.ADMIN: Confirm.CONSOLE,
    }[effect]
    principal = (
        PrincipalRule.HUMAN_UNDELEGATED if effect is Effect.ADMIN else PrincipalRule.ANY
    )
    return effect, confirm, principal


DescriptorFor = Callable[[str, str, Any], Awaitable[tuple[Any, str | None]]]


@dataclass(frozen=True, slots=True)
class AdmittedTool:
    """Caller-filtered descriptor from the trusted live fleet catalog."""

    annotations: Any
    effect_override: str | None
    required_scopes: frozenset[str]
    credential_mode: str
    executor_scopes: frozenset[str] = frozenset()
    subject_id: str | None = None
    #: The tool's input schema declares a boolean ``confirm`` argument.
    confirm_argument: bool = False
    #: The arguments that the input schema names; ``None`` when it names none at all.
    argument_names: frozenset[str] | None = None
    #: The input schema, by which wrong arguments are refused before the call.
    schema: Any = None
    #: An external tool whose call needs a person's approval each time: its
    #: approved effect is not read and the operator did not list it as unattended.
    attended_only: bool = False
    #: The server the call was admitted for: its address, whether it is switched on,
    #: and the proven release. Empty for a server outside the registry.
    connection: tuple[Any, ...] = ()
    #: ``unproven`` while the release of the connector is not proven yet.
    release: str = ""
    #: The argument paths the tool declares as secret; ``None`` when none could be read.
    secret_arguments: frozenset[str] | None = None
    #: The answer holds a new secret, so no record keeps it (ARBORA-A2A-R022.5).
    mints: bool = False
    #: The system behind the tool holds secrets (ARBORA-A2A-R022.5.1).
    sealed: bool = False
    #: The argument paths that its accepted pack calls identifiers and no secrets.
    plain_arguments: frozenset[str] = frozenset()
    #: The argument values that the tool's input schema fixes.
    fixed_values: FixedValues = frozenset()
    #: The digest of what the tool says about itself (:func:`definition_digest`).
    definition: str = ""
    #: The accepted pack leaves the effect of each call to the connector.
    effect_by_call: bool = False


#: What a changed field of an admitted tool means to the caller.
_CHANGED: Mapping[str, str] = MappingProxyType(
    {
        "annotations": "the declared effect",
        "effect_override": "the declared effect",
        "required_scopes": "the required scopes",
        "attended_only": "the approval rule",
        "connection": "the server, its address or its proven release",
        "release": "its proven release",
        "secret_arguments": "the declared secret arguments",
        "plain_arguments": "the arguments that it calls no secret",
        "fixed_values": "the input schema",
        "argument_names": "the input schema",
        "schema": "the input schema",
        "confirm_argument": "the input schema",
        "definition": "the definition of the tool",
        "effect_by_call": "who judges the effect of a call",
    }
)


def _what_changed(admitted: AdmittedTool, now: AdmittedTool | None) -> str:
    if now is None:
        return "the tool is held or no longer served"
    now = _as_admitted(admitted, now)
    names = (field.name for field in fields(AdmittedTool))
    changed = [n for n in names if getattr(admitted, n) != getattr(now, n)]
    return ", ".join(
        dict.fromkeys(_CHANGED.get(n, "the credential rule") for n in changed)
    )


def _refuse_for_a_moment(server: str, stopped: Unsent) -> NoReturn:
    """Refuse a call that is worth another try (R101.26).

    Arbora says so itself, so a run comes back by itself.
    """
    from arbora.api.invoke.pipeline import OperationRefused

    raise OperationRefused("UNAVAILABLE", {"server": server, **stopped.told()})


def _refuse_changed(server: str, changed: str) -> NoReturn:
    """Refuse a call whose admission does not hold any more; nothing was sent (R101.26)."""
    _refuse_for_a_moment(server, unsent(changed))


def _refuse_unsent(server: str, tool: str, stopped: Any) -> None:
    """Refuse a call that was stopped before it was sent, with the reason of that place."""
    if not isinstance(stopped, Unsent):
        return
    if "retry_after_s" in stopped.told():
        _refuse_for_a_moment(server, stopped)
    raise FleetRefusal(
        "UNAVAILABLE",
        server,
        tool,
        detail=fleet_detail(stopped.what),
        told=stopped.told(),
    )


def _as_admitted(admitted: AdmittedTool, now: AdmittedTool) -> AdmittedTool:
    """The present tool, seen as admitted where it only asks for less than before."""
    if not _proven_meanwhile(admitted, now):
        return _no_milder(admitted, now)
    return replace(
        admitted,
        required_scopes=now.required_scopes,
        secret_arguments=now.secret_arguments,
        mints=now.mints,
        sealed=now.sealed,
        plain_arguments=now.plain_arguments,
        fixed_values=now.fixed_values,
        definition=now.definition,
    )


def _no_milder(admitted: AdmittedTool, now: AdmittedTool) -> AdmittedTool:
    if _strictness(now) >= _strictness(admitted):
        return now
    return replace(
        now,
        effect_override=admitted.effect_override,
        attended_only=admitted.attended_only,
    )


def _proven_meanwhile(admitted: AdmittedTool, now: AdmittedTool) -> bool:
    """The proof came while the call waited, and it asks for no stricter handling.

    The call goes on as it was admitted: with the caller's own credential.
    """
    same_server = (*admitted.connection[:-1], bound_release(admitted.definition)) == (
        *now.connection[:-1],
        bound_release(now.definition),
    )
    proven = (bool(admitted.release), bool(now.release)) == (True, False)
    asked = _strictness(admitted) >= _strictness(now)
    return same_server and proven and asked


def _order(effect: Effect) -> int:
    return EFFECT_ORDER.index(effect.value)


def _address_digest(tool: AdmittedTool) -> str:
    """The facts of the server without its proof, which can still arrive."""
    known = repr(tool.connection[:-1])
    return hashlib.sha256(known.encode()).hexdigest() if tool.connection else ""


def _strictness(tool: AdmittedTool) -> int:
    effect = annotation_effect(tool.annotations, override=tool.effect_override)[0]
    return _order(effect)


def _connection(server: str) -> tuple[Any, ...]:
    """The facts of the registry and the release proof that a call rests on."""
    policy = policy_for(server)
    if policy.registration is None:
        return ()
    return (
        policy.server_class,
        policy.callable,
        policy.registration.endpoint_fields(),
        proven_evidence(server),
    )


ToolFor = Callable[[str, str, Any], Awaitable[AdmittedTool]]
CurrentTool = Callable[[str, str], Awaitable[AdmittedTool | None]]
PolicyCheck = Callable[[str, str, Any], Awaitable[bool]]


# One caller-credential child call: ``(server, tool, arguments, caller)``.
# The pipeline adds ``approval_ref=`` (ARBORA-OPS-R009.5) only when the call
# was approved, so a transport that never sees an approval needs no parameter.
DelegatedCall = Callable[..., Awaitable[Any]]
# A service callback must stamp every durable child record with the verified
# owner's canonical principal reference. The generic multiplexer dispatcher
# cannot prove that property and must not be bound here. Positional:
# ``(server, tool, arguments, caller, owner_ref, registry_digest)``, plus the
# optional ``approval_ref=`` keyword.
ServiceCall = Callable[..., Awaitable[Any]]


def _require_admitted_target(item: Any, server: str, tool: str) -> None:
    if (
        item is None
        or getattr(item, "kind", None) != "tool"
        or getattr(item, "server", None) != server
        or getattr(item, "name", None) != tool
    ):
        raise PermissionError("fleet tool is not admitted")


def _require_service_authority(
    mode: str, executor_scopes: frozenset[str], subject_id: Any
) -> None:
    if mode == "service" and (
        not isinstance(executor_scopes, frozenset)
        or not executor_scopes
        or not isinstance(subject_id, str)
        or not subject_id
    ):
        raise RuntimeError("service child authority metadata is incomplete")


def _is_scope_set(value: object) -> bool:
    return isinstance(value, frozenset) and all(
        isinstance(scope, str) and scope for scope in value
    )


def _descriptor_metadata_complete(descriptor: AdmittedTool) -> bool:
    return (
        isinstance(descriptor, AdmittedTool)
        and _is_scope_set(descriptor.required_scopes)
        and descriptor.credential_mode in {"delegated", "service"}
        and _is_scope_set(descriptor.executor_scopes)
    )


def _require_descriptor_authority(descriptor: AdmittedTool) -> None:
    if not _descriptor_metadata_complete(descriptor):
        raise RuntimeError("fleet tool authority metadata is incomplete")
    _require_service_authority(
        descriptor.credential_mode, descriptor.executor_scopes, descriptor.subject_id
    )
    if descriptor.credential_mode == "service" and not descriptor.required_scopes:
        raise RuntimeError("service child caller scopes are required")
    if descriptor.credential_mode == "delegated" and (
        descriptor.executor_scopes or descriptor.subject_id is not None
    ):
        raise RuntimeError("delegated child cannot carry service authority")


def tool_for_multiplexer_ops(ops: Any) -> ToolFor:
    """Read private effect/credential metadata from the admitted fleet item.

    The service must derive these fields from verified EG manifest and live
    child probe data. None of them may come from call arguments or a public
    catalog response.
    """

    async def tool_for(server: str, tool: str, caller: Any) -> AdmittedTool:
        connection = _connection(server)  # read first: a change after it is seen
        item = await ops.admitted_tool(caller, server, tool)
        return _described(item, server, tool, connection)

    return tool_for


def current_tool_for_ops(ops: Any) -> CurrentTool:
    """Read the tool as the kept catalog holds it now, without asking its server."""

    async def current(server: str, tool: str) -> AdmittedTool | None:
        connection = _connection(server)
        item = await ops.current_tool(server, tool)
        return None if item is None else _described(item, server, tool, connection)

    return current


def _described(
    item: Any, server: str, tool: str, connection: tuple[Any, ...]
) -> AdmittedTool:
    _require_admitted_target(item, server, tool)
    scopes = getattr(item, "required_scopes", None)
    mode = getattr(item, "credential_mode", None)
    if not isinstance(scopes, frozenset) or mode not in {"delegated", "service"}:
        raise RuntimeError("fleet tool authority metadata is incomplete")
    executor_scopes: frozenset[str] = getattr(item, "executor_scopes", frozenset())
    subject_id = getattr(item, "subject_id", None)
    _require_service_authority(mode, executor_scopes, subject_id)
    return AdmittedTool(
        annotations=getattr(item, "annotations", None),
        effect_override=getattr(item, "effect_override", None),
        required_scopes=scopes,
        credential_mode=mode,
        executor_scopes=executor_scopes,
        # Catalog component identity also exists for delegated children;
        # it is not a service-executor subject grant.
        subject_id=subject_id if mode == "service" else None,
        confirm_argument=declares_confirm(getattr(item, "schema", None)),
        argument_names=argument_names(getattr(item, "schema", None)),
        schema=getattr(item, "schema", None),
        attended_only=_attended_only(item),
        connection=connection,
        release=_release_mark(item),
        secret_arguments=getattr(item, "secret_arguments", None),
        mints=getattr(item, "mints", False),
        sealed=getattr(item, "sealed", False),
        plain_arguments=getattr(item, "plain_arguments", frozenset()),
        fixed_values=fixed_values(getattr(item, "schema", None)),
        definition=bound_definition(item),
        effect_by_call=getattr(item, "effect_by_call", False) is True,
    )


def bound_definition(item: Any) -> str:
    """What a plan is bound to: the tool's own definition and the release that serves it.

    The person who approves decides about this release. Another one gets a new question,
    also when its tool says the same about itself (ARBORA-OPS-R918.54).
    """
    from arbora.fleet.release_proof import release_name

    release = release_name(str(getattr(item, "server", None) or ""))
    return bound_tool(definition_digest(item), release)


def _release_mark(item: Any) -> str:
    """``unproven`` while the release of the item's connector is not proven yet."""
    return str((getattr(item, "details", None) or {}).get("release") or "")


def _refuse_unread(server: str, descriptor: AdmittedTool) -> None:
    """Ask nobody about a tool while arbora does not know what it declares (R101.27)."""
    from arbora.fleet.not_ready import refuse_not_ready
    from arbora.fleet.release_proof import UNREAD

    if descriptor.release == UNREAD:
        refuse_not_ready(server)


def _attended_only(item: Any) -> bool:
    """Whether the admitted item is an external tool that needs approval per call."""
    return (getattr(item, "details", None) or {}).get("attended_only") is True


def _attended_confirm(descriptor: Any, confirm: Confirm, stops: Any = None) -> Confirm:
    """A plan, approved by a person, gates each call of an attended-only tool.

    ``stops`` is set for a reviewed stop of an own connector, which waits for nobody.
    """
    if not all((descriptor.attended_only, stops is None)):
        return confirm
    return {Confirm.NONE: Confirm.PLAN}.get(confirm, confirm)


def _refuse_unasked(server: str, tool: str, confirm: Confirm, decision: Any) -> None:
    """A call without the decision of ``fleet.call`` asked nobody, so it may need nobody."""
    if decision is None and confirm is not Confirm.NONE:
        raise FleetRefusal(
            "CONFIRMATION_REQUIRED",
            server,
            tool,
            detail="nothing has run; call act(op='fleet.call') for this tool without "
            "execute to get the plan that confirms it",
        )


def _refuse_unknown_claim(descriptor: AdmittedTool, arguments: Any) -> None:
    """An argument such as ``confirm`` that the tool does not have never reaches it."""
    from arbora.api.invoke.pipeline import OperationRefused

    claim = unknown_claim(arguments, getattr(descriptor, "argument_names", None))
    if claim:
        raise OperationRefused(
            "INVALID_ARGUMENT",
            {
                "field": f"arguments.{claim}"[:128],
                "reason": "the tool has no such argument, and it is no approval; "
                "call without it, and arbora asks where the tool needs that",
            },
        )


def _refuse_misfit(descriptor: AdmittedTool, arguments: Any) -> None:
    """Arguments that the tool does not have are refused here, with those it has."""
    from arbora.api.invoke.pipeline import OperationRefused

    if fault := argument_fault(descriptor.schema, arguments):
        raise OperationRefused("INVALID_ARGUMENT", fault)


def _confirmed_arguments(
    server: str, tool: str, descriptor: AdmittedTool, arguments: Mapping[str, Any]
) -> Mapping[str, Any]:
    """Pass ``confirm=true`` to a declaring tool under a consumed plan."""
    from arbora.api.domain.fleet.plan_confirmation import plan_confirmed

    if (
        getattr(descriptor, "confirm_argument", False) is True
        and plan_confirmed(server, tool)
        and "confirm" not in arguments
    ):
        return {**arguments, "confirm": True}
    return arguments


#: One relayed prompt get or resource read may take at most this long.
SURFACE_RELAY_TIMEOUT_S = 30.0


@contextmanager
def _verified_delegation(caller: Any) -> Iterator[None]:
    """Bind the caller's verified actor and session for one child request.

    The local person of an installation without sign-in counts when arbora admitted them.
    """
    from arbora.security.actor_context import use_actor
    from arbora.security.session import use_session

    session = caller.session
    if session is None:
        raise PermissionError("verified delegated session is required")
    actor = session.actor
    if (
        (actor.authenticated is not True and not admitted_actor(actor))
        or str(actor.actor_id) != caller.principal
        or str(actor.tenant_id) != caller.tenant
    ):
        raise PermissionError("delegated caller does not match verified session")
    with use_actor(actor), use_session(session):
        yield


def oauth_delegated_call_for_mux(mux: Any) -> DelegatedCall:
    """Use one dedicated child session per call; never the shared pool.

    ``call_admitted_child_once`` uses the caller's own grant for an
    OAuth-gated child and Arbora's service credential for any other child.
    """

    async def delegated(
        server: str,
        tool: str,
        arguments: Mapping[str, Any],
        caller: Any,
        *,
        approval_ref: str = "",
    ) -> Any:
        with _verified_delegation(caller):
            result = await mux.call_admitted_child_once(
                server, tool, dict(arguments), **approval_kwargs(approval_ref)
            )
        _refuse_unsent(server, tool, result)
        if bool(getattr(result, "is_error", getattr(result, "isError", False))):
            raise FleetRefusal(
                _child_error_code(result),
                server,
                tool,
                detail=fleet_detail(_child_error_text(result)),
            )
        return result.model_dump(mode="json", by_alias=True)

    return delegated


def _owner_identity_confirmed(
    *,
    caller: Any,
    service_identity: bool,
    owner: str | None,
    owner_ref: str | None,
    expected_owner_ref: str,
) -> bool:
    return (
        service_identity is True
        and owner == caller.principal
        and owner_ref == expected_owner_ref
    )


def _fleet_decision_matches(fleet_decision: Any, descriptor: AdmittedTool) -> bool:
    return (
        fleet_decision is not None
        and fleet_decision.credential_mode == "service"
        and fleet_decision.executor is Executor.SERVICE
        and fleet_decision.subject_id == descriptor.subject_id
        and fleet_decision.executor_scopes == descriptor.executor_scopes
        and fleet_decision.required_scopes == descriptor.required_scopes
    )


def _validated_service_owner_ref(
    *,
    server: str,
    caller: Any,
    descriptor: AdmittedTool,
    service_identity: bool,
    owner: str | None,
    owner_ref: str | None,
    fleet_decision: Any,
    registry_digest: str,
) -> str:
    """Return ``owner_ref`` once every service-credential authority matches.

    Returning the confirmed value (rather than leaving the caller's own
    ``str | None`` in scope) is what lets the one dispatch call that follows
    pass it to a transport expecting a plain ``str``.
    """
    expected_owner_ref = (
        "principal:sha256:" + hashlib.sha256(caller.principal.encode()).hexdigest()
    )
    identity_ok = _owner_identity_confirmed(
        caller=caller,
        service_identity=service_identity,
        owner=owner,
        owner_ref=owner_ref,
        expected_owner_ref=expected_owner_ref,
    )
    if (
        not identity_ok
        or not _fleet_decision_matches(fleet_decision, descriptor)
        or not registry_digest
    ):
        _refuse_changed(server, "the credential rule")
    return expected_owner_ref


def _unapproved_refusal(refusal: FleetRefusal, needs_approval: bool) -> FleetRefusal:
    """``APPROVAL_REQUIRED`` only for the typed refusal before any effect.

    An error of the tool may carry the same code after an effect. It must not lead to
    a plan, because an approved plan would run the call a second time.
    """
    if needs_approval:
        return FleetRefusal("APPROVAL_REQUIRED", refusal.server, refusal.tool)
    if refusal.code == "APPROVAL_REQUIRED":
        return FleetRefusal(
            "CHILD_REFUSED", refusal.server, refusal.tool, detail=refusal.detail
        )
    return refusal


class FleetGateway:
    """One direct-call authority boundary around an injected child dispatcher.

    The delegated dispatcher must use the caller's credential. Service-credential
    children remain closed until a separate owner-stamped SERVICE binding exists.
    """

    def __init__(
        self,
        *,
        tool_for: ToolFor,
        policy_check: PolicyCheck,
        delegated_call: DelegatedCall,
        confirming_tools: ConfirmingTools,
        asked_calls: AskedCalls = UNLISTED,
        catalog_ops: Any | None = None,
        service_call: ServiceCall | None = None,
        surface_mux: Any | None = None,
        current_tool: CurrentTool | None = None,
        payment_servers: Callable[[], Iterable[str]] = tuple,
    ) -> None:
        self._payment_servers = payment_servers
        self._current_tool = current_tool
        self._confirming_tools = confirming_tools
        self._asked_calls = asked_calls
        self._by_call_trust = ByCallTrust()
        self._surface_mux = surface_mux
        self._tool_for = tool_for
        self._policy_check = policy_check
        self._delegated_call = delegated_call
        self._catalog_ops = catalog_ops
        self._service_call = service_call

    def _catalog(
        self, caller: Any, scope: str, *, session_required: bool = False
    ) -> Any:
        if scope not in caller.effective_scopes:
            raise PermissionError(f"{scope} is required")
        if session_required and caller.session is None:
            raise PermissionError("verified fleet session is required")
        if self._catalog_ops is None:
            raise RuntimeError("fleet catalog operations are not bound")
        return self._catalog_ops

    async def search(self, caller: Any, **params: Any) -> Any:
        return await self._catalog(caller, "mcp:discover").search(caller, **params)

    async def list(self, caller: Any, **params: Any) -> Any:
        return await self._catalog(caller, "mcp:discover").list(caller, **params)

    async def servers(self, caller: Any, **params: Any) -> Any:
        return await self._catalog(caller, "mcp:discover").servers(caller, **params)

    async def tools(self, caller: Any, **params: Any) -> Any:
        return await self._catalog(caller, "mcp:discover").tools(caller, **params)

    async def server_groups(self, caller: Any, servers: Iterable[str]) -> Any:
        return await self._catalog(caller, "mcp:discover").server_groups(
            caller, servers
        )

    async def with_capability(self, caller: Any, capability: str) -> Any:
        return await self._catalog(caller, "mcp:discover").with_capability(
            caller, capability
        )

    async def tool_set(self, caller: Any) -> Any:
        return await self._catalog(caller, "mcp:discover").tool_set(caller)

    async def waiting_servers(self, caller: Any) -> Any:
        return await self._catalog(caller, "mcp:discover").waiting_servers(caller)

    async def catalog_item(self, caller: Any, item_id: str) -> Any:
        return await self._catalog(caller, "mcp:discover").catalog_item(caller, item_id)

    async def catalog(
        self, caller: Any, *, server: str = "", include_tools: bool = True
    ) -> Any:
        """One server's catalog (R063).

        A named server reads the same catalog snapshot as
        ``fleet.catalog.list`` (ARBORA-FLEET-R040.3); the unnamed fleet
        listing stays the multiplexer's ``list_catalog``."""
        if "mcp:discover" not in caller.effective_scopes:
            raise PermissionError("mcp:discover is required")
        ops = getattr(self, "_catalog_ops", None)
        if server and ops is not None:
            return await ops.server_catalog(caller, server)
        return await self._relay_mux().list_catalog(
            server=server, include_tools=include_tools
        )

    async def said_by(self, server: str, tool: str) -> Declared:
        """What a tool says about its secrets, for the record of a run (R022.5)."""
        ops = self._catalog_ops
        item = None if ops is None else await ops.held_tool(server, tool)
        sealed = self._asked_calls.holds_secrets(server)
        if item is None:
            return NOTHING_SAID._replace(sealed=sealed)
        sealed = sealed or item.sealed
        return Declared(item.secret_arguments, item.plain_arguments, item.mints, sealed)

    async def prompts_list(self, caller: Any, **params: Any) -> Any:
        return await self._catalog(caller, "mcp:discover").relay_list(
            caller, "prompts", **params
        )

    async def resources_list(self, caller: Any, **params: Any) -> Any:
        return await self._catalog(caller, "mcp:discover").relay_list(
            caller, "resources", **params
        )

    def _require_open(self, server: str, caller: Any) -> None:
        """Hold a prompt or a resource to the rules of a call (ARBORA-FLEET-R040.5).

        The content of a server with secrets goes only to the person who asked.
        """
        self._asked_calls.require_direct(server, caller)
        mark_connector_call(silent=self._asked_calls.holds_secrets(server))

    def _relay_mux(self) -> Any:
        if self._surface_mux is None:
            raise RuntimeError("fleet surface relay is not bound")
        return self._surface_mux

    async def prompts_get(
        self,
        caller: Any,
        *,
        server: str,
        name: str,
        arguments: Mapping[str, str] | None = None,
    ) -> Any:
        ops = self._catalog(caller, "mcp:delegate")
        mux = self._relay_mux()
        self._require_open(server, caller)
        item = await ops.admitted_surface_item(caller, "prompts", server, name)
        supplied = dict(arguments or {})
        _require_prompt_arguments(item, supplied)
        asked = _asked_at_each_read(ops, caller, "prompts", server, name)
        with _verified_delegation(caller), asked:
            try:
                rendered = await mux.get_server_prompt(
                    server_name=server,
                    name=name,
                    arguments=supplied,
                    timeout=SURFACE_RELAY_TIMEOUT_S,
                )
            except Exception as exc:
                raise _prompt_refusal(exc, server, name) from exc
        self._learn_text(server, rendered)
        return _with_listed_details(rendered, getattr(item, "details", None))

    async def declarations(self, caller: Any) -> dict[str, str | None]:
        """The declaration of each connector for this caller, without a call to any.

        A server that holds secrets is left to :meth:`resources_read`, which decides
        who may read its content (ARBORA-FLEET-R040.5).
        """
        with _verified_delegation(caller):
            found = await self._catalog(caller, "mcp:delegate").declarations(caller)
        return self._asked_calls.told_openly(found, caller)

    def connection_states(self, caller: Any) -> dict[str, str]:
        """The state of arbora's connection to each connector, without a call to any."""
        return self._catalog(caller, "mcp:discover").connection_states(caller)

    async def resources_read(self, caller: Any, *, server: str, uri: str) -> Any:
        ops = self._catalog(caller, "mcp:delegate")
        mux = self._relay_mux()
        self._require_open(server, caller)
        await ops.admitted_surface_item(caller, "resources", server, uri)
        asked = _asked_at_each_read(ops, caller, "resources", server, uri)
        with _verified_delegation(caller), asked:
            read = await mux.read_server_resource(
                server_name=server, uri=uri, timeout=SURFACE_RELAY_TIMEOUT_S
            )
        self._learn_text(server, read)
        return read

    def _learn_text(self, server: str, text: Any) -> None:
        """Hide the content of a system that holds secrets from now on (R022.5.1)."""
        sealed = self._asked_calls.holds_secrets(server)
        learn_answer(plain_answer(text), NOTHING_SAID._replace(sealed=sealed))

    async def status(self, caller: Any, **params: Any) -> Any:
        # require_full_coverage is the handler's strict-mode flag, not an
        # ops parameter.
        params.pop("require_full_coverage", None)
        status = await self._catalog(caller, "mcp:discover").status(caller, **params)
        unknown = unregistered_payment_servers(self._payment_servers())
        return {
            **status,
            "unregistered_payment_servers": unknown,
            "unmarked_secret_systems": self._asked_calls.unmarked_secret_systems(),
        }

    async def load(self, caller: Any, **params: Any) -> Any:
        return await self._catalog(caller, "mcp:delegate", session_required=True).load(
            caller, **params
        )

    async def unload(self, caller: Any, **params: Any) -> Any:
        if not any(
            (
                params.get("items"),
                params.get("servers"),
                params.get("kinds"),
                params.get("groups"),
                params.get("all_items"),
            )
        ):
            raise ValueError("unload requires a target")
        return await self._catalog(
            caller, "mcp:delegate", session_required=True
        ).unload(caller, **params)

    async def pin(self, caller: Any, **params: Any) -> Any:
        return await self._catalog(caller, "mcp:delegate", session_required=True).pin(
            caller, items=params.get("items", ())
        )

    async def unpin(self, caller: Any, **params: Any) -> Any:
        return await self._catalog(caller, "mcp:delegate", session_required=True).unpin(
            caller, items=params.get("items", ())
        )

    async def catalog_refresh(self, caller: Any, **params: Any) -> Any:
        # The op's own scopes (fleet:control) gate the pipeline.
        return await self._catalog(caller, "fleet:control").refresh_catalog(
            caller, servers=params.get("servers", ())
        )

    async def pins_list(self, caller: Any, **params: Any) -> Any:
        # The op's own scopes (fleet:control, mcp:admin) gate the pipeline;
        # the tenant-wide read needs no session of the caller's.
        return await self._catalog(caller, "fleet:control").pins_list(
            caller,
            cursor=params.get("cursor"),
            limit=params.get("limit", 50),
        )

    async def _admitted_or_near(
        self, caller: Any, server: str, tool: str
    ) -> AdmittedTool:
        """The admitted tool; the refusal of another one names those like it."""
        try:
            return await self._admitted_tool(caller, server, tool)
        except ToolNotCallable as unknown:
            unknown.nearest = await self._near(caller, server, tool)
            raise

    async def _near(self, caller: Any, server: str, tool: str) -> tuple[str, ...]:
        """The tools like this one that the caller sees; none without the right to look."""
        if "mcp:discover" not in caller.effective_scopes:
            return ()
        asked = f"{server}/{tool}"
        try:
            seen = await self._catalog(caller, "mcp:discover").tool_names(caller)
        except Exception:
            logger.warning("no near names for an unknown tool", exc_info=True)
            return ()
        names = (f"{home}/{name}" for home, held in seen.items() for name in held)
        return tuple(nearest(asked, (name for name in names if name != asked)))

    async def effect(
        self, _op: Any, params: Mapping[str, Any], caller: Any
    ) -> FleetCallDecision:
        """Resolve B's canonical decision using current admitted authority only."""
        server, tool = params["server"], params["tool"]
        self._asked_calls.require_direct(server, caller)
        target = shown_target(tool, params.get("arguments"))
        descriptor = await self._admitted_or_near(caller, server, tool)
        _refuse_unread(server, descriptor)
        decision = await beside_the_loop(
            params.get("arguments"),
            partial(self._decision, params, descriptor, target, caller),
        )
        call = (decision.effect, params.get("arguments"))
        judges = await self._judged_by_connector(server, tool, descriptor, call)
        return replace(decision, effect_by_call=judges)

    def _decision(
        self,
        params: Mapping[str, Any],
        descriptor: AdmittedTool,
        target: FixedValues,
        caller: Any,
    ) -> FleetCallDecision:
        from arbora.api.invoke import FleetCallDecision

        server, tool = params["server"], params["tool"]
        effect, confirm, principal = self._judged(
            server, tool, descriptor, params.get("arguments")
        )
        self._require_named(server, tool, descriptor, params.get("arguments"), caller)
        self._asked_calls.require_pack(server, effect)
        stops = self._asked_calls.free_in_run(server, tool, params.get("arguments"))
        service = descriptor.credential_mode == "service"
        if service and self._service_call is None:
            raise RuntimeError("owner-stamped service child adapter is unavailable")
        return FleetCallDecision(
            effect=effect,
            confirm=_attended_confirm(descriptor, confirm, stops),
            principals=principal,
            executor=Executor.SERVICE if service else Executor.CALLER,
            required_scopes=descriptor.required_scopes,
            executor_scopes=descriptor.executor_scopes,
            subject_id=descriptor.subject_id,
            credential_mode=descriptor.credential_mode,
            resource_protocol=getattr(descriptor, "resource_protocol", None),
            resource_param=getattr(descriptor, "resource_param", None),
            release=descriptor.release,
            secret_arguments=descriptor.secret_arguments,
            plain_arguments=descriptor.plain_arguments,
            fixed_values=descriptor.fixed_values | target,
            confirm_argument=descriptor.confirm_argument,
            definition=descriptor.definition,
            address=_address_digest(descriptor),
            built_in_rule=self._asked_calls.built_in(
                server, tool, effect, params.get("arguments")
            ),
            free_in_run=stops,
            asked_because=self._why_single(server, tool, descriptor, params),
            pays=self._asked_calls.pays(
                server,
                tool,
                params.get("arguments"),
                self._declared(server, tool, descriptor, params.get("arguments"))[0],
            ),
            only_a_person=self._asked_calls.only_a_person(
                server,
                tool,
                _hint(descriptor.annotations, "destructive_hint", "destructiveHint"),
                params.get("arguments"),
            ),
        )

    async def call_class(self, caller: Any, params: Mapping[str, Any]) -> CallClass:
        """What a call of the caller counts as, before it is made (ARBORA-OPS-R867.24)."""
        server, tool = str(params.get("server")), str(params.get("tool"))
        descriptor = await self._admitted_tool(caller, server, tool)
        return self._class_of(server, tool, descriptor, params.get("arguments"))

    def _class_of(
        self, server: str, tool: str, descriptor: AdmittedTool, arguments: Any
    ) -> CallClass:
        declared = self._declared(server, tool, descriptor, arguments)[0]
        return self._asked_calls.call_class(server, tool, declared, arguments)

    def _why_single(
        self,
        server: str,
        tool: str,
        descriptor: AdmittedTool,
        params: Mapping[str, Any],
    ) -> str:
        """The reasons for a question of its own, as the text that a plan keeps."""
        found = self._class_of(server, tool, descriptor, params.get("arguments"))
        return ",".join(found.why)

    def _judged(
        self, server: str, tool: str, descriptor: AdmittedTool, arguments: Any
    ) -> tuple[Effect, Confirm, PrincipalRule]:
        """What the call counts as: the declared effect, or more where a person is asked."""
        _refuse_unknown_claim(descriptor, arguments)
        _refuse_misfit(descriptor, arguments)
        declared = self._declared(server, tool, descriptor, arguments)
        return self._asked_calls.judged(server, tool, declared, arguments)

    def _require_named(self, server: str, tool: str, *facts: Any) -> None:
        """The tool, the arguments and the caller, against the lists of the server."""
        descriptor, arguments, caller = facts
        declared = self._declared(server, tool, descriptor, arguments)[0]
        self._asked_calls.require_named(server, tool, (declared, arguments), caller)

    def _judged_now(
        self, caller: Any, server: str, tool: str, *facts: Any
    ) -> tuple[Any, Any]:
        """What the call counts as when it leaves, and why a run may make it."""
        self._require_named(server, tool, *facts, caller)
        judged = self._judged(server, tool, *facts)
        return judged, self._asked_calls.free_in_run(server, tool, facts[-1])

    def _declared(
        self, server: str, tool: str, descriptor: AdmittedTool, arguments: Any
    ) -> tuple[Effect, Confirm, PrincipalRule]:
        """What the tool itself says that a call does."""
        return annotation_effect(
            descriptor.annotations,
            override=descriptor.effect_override,
            confirming=self._confirming_tools.needs_confirmation(
                server, tool, descriptor, arguments
            ),
        )

    async def _judged_by_connector(
        self,
        server: str,
        tool: str,
        descriptor: AdmittedTool,
        call: tuple[Effect, Any],
    ) -> bool:
        """Whether the connector itself may judge this call (ARBORA-OPS-R867.6).

        ``call`` is the effect that arbora sees in it, and its arguments.
        """
        effect, arguments = call
        if effect is not Effect.DESTRUCTIVE:
            return False
        known = self._confirming_tools.judged_by_call(server, tool, descriptor)
        leaves = known and self._asked_calls.connector_may_judge(
            server, tool, arguments
        )
        return leaves and await self._by_call_trust.may_judge(server)

    async def call_without_approval(
        self, caller: Any, server: str, tool: str, arguments: Mapping[str, Any]
    ) -> Any:
        """Send one call that has no approval, and say so (ARBORA-OPS-R867.6).

        The connector refuses a destructive call before any effect, which answers
        ``APPROVAL_REQUIRED`` here. An answer that reports a destructive effect, or
        no known one, ends the trust in the connector.
        """
        self._asked_calls.require_direct(server, caller)
        mark_connector_call(silent=self._asked_calls.holds_secrets(server))
        arguments = claim_values(arguments)
        descriptor = await self._admitted_again(caller, server, tool)
        effect = self._judged(server, tool, descriptor, arguments)[0]
        self._require_named(server, tool, descriptor, arguments, caller)
        judged = await self._judged_by_connector(
            server, tool, descriptor, (effect, arguments)
        )
        if not judged:
            _refuse_changed(server, "who judges the effect of a call")
        commit_native_dispatch(server, tool, caller)
        result = await self._send_unapproved(
            descriptor, server, tool, arguments, caller
        )
        return self._confirming_tools.refuse_cancelled(result, server, tool)

    async def _send_unapproved(
        self,
        descriptor: AdmittedTool,
        server: str,
        tool: str,
        arguments: Mapping[str, Any],
        caller: Any,
    ) -> Any:
        """The one sending of such a call, and what its answer does to the trust."""
        send = partial(self._send, self._delegated_call, descriptor)
        with unapproved_call(server, tool) as sent:
            try:
                return await send(
                    server, tool, arguments, caller, agreed=Effect.DESTRUCTIVE
                )
            except FleetRefusal as refusal:
                raise _unapproved_refusal(refusal, sent.needs_approval) from refusal
            finally:
                trace_effect(sent, caller)
                if sent.broke_the_contract:
                    await self._by_call_trust.end_trust(sent, caller)

    async def _admitted_tool(self, caller: Any, server: str, tool: str) -> AdmittedTool:
        if "mcp:delegate" not in caller.effective_scopes:
            raise PermissionError("mcp:delegate is required")
        if caller.session is None:
            raise PermissionError("verified fleet session is required")
        descriptor = await self._tool_for(server, tool, caller)
        _require_descriptor_authority(descriptor)
        if not descriptor.required_scopes.issubset(caller.effective_scopes):
            raise ToolNotCallable("child scopes are required")
        if await self._policy_check(server, tool, caller) is not True:
            raise ToolNotCallable("fleet call denied by policy")
        return descriptor

    async def _admitted_again(
        self, caller: Any, server: str, tool: str
    ) -> AdmittedTool:
        """The tool directly before the call; it was admitted a moment ago."""
        try:
            descriptor = await self._admitted_tool(caller, server, tool)
        except FleetScopeRequired:
            raise
        except (RuntimeError, PermissionError) as exc:
            logger.warning("%s: %s is not admitted any more: %s", server, tool, exc)
            _refuse_changed(server, "the tool or who may call it")
        _refuse_unread(server, descriptor)
        return descriptor

    async def _check_service_call(
        self, send: DelegatedCall, server: str, check: Callable[[], Awaitable[str]]
    ) -> None:
        """Check here; the transport of a delegated call asks when its session is open."""
        if send is self._service_call and (changed := await check()):
            _refuse_changed(server, changed)

    async def _send(
        self,
        send: DelegatedCall,
        admitted: AdmittedTool,
        server: str,
        tool: str,
        arguments: Mapping[str, Any],
        caller: Any,
        *args: Any,
        agreed: Effect,
        **options: Any,
    ) -> Any:
        """Send one admitted call; the transport checks the admission before dispatch."""

        async def unchanged() -> str:
            if self._current_tool is None:
                return ""
            return _what_changed(admitted, await self._current_tool(server, tool))

        check = _with_present_rights(caller, unchanged)
        await self._check_service_call(send, server, check)
        token, effect = _ADMISSION.set(check), _AGREED.set(agreed)
        try:
            return await send(server, tool, arguments, caller, *args, **options)
        finally:
            _AGREED.reset(effect)
            _ADMISSION.reset(token)

    async def call(
        self,
        caller: Any,
        server: str,
        tool: str,
        arguments: Mapping[str, Any],
        *,
        expected_effect: Effect,
        service_identity: bool = False,
        owner: str | None = None,
        owner_ref: str | None = None,
        fleet_decision: Any = None,
        registry_digest: str = "",
        approval_ref: str = "",
        approval_scope: ApprovalScope | None = None,
    ) -> Any:
        self._asked_calls.require_direct(server, caller)
        mark_connector_call(silent=self._asked_calls.holds_secrets(server))
        # The pipeline freezes arguments (nested objects are read-only
        # mappings, arrays are tuples). Children take plain JSON, so thaw once
        # here, the single hand-off to every child transport.
        arguments = claim_values(arguments)
        descriptor = await self._admitted_again(caller, server, tool)
        said = self._kept_silent(server, descriptor)
        learn_call(tool, arguments, said)
        judged, stops = await beside_the_loop(
            arguments,
            partial(self._judged_now, caller, server, tool, descriptor, arguments),
        )
        # An approval for a stricter effect holds; a milder one covers nothing stricter.
        if _order(judged[0]) > _order(expected_effect):
            _refuse_changed(server, "what the call may do")
        confirm = _attended_confirm(descriptor, judged[1], stops)
        _refuse_unasked(server, tool, confirm, fleet_decision)
        arguments = _confirmed_arguments(server, tool, descriptor, arguments)
        # The proof binds the arguments exactly as they leave arbora.
        scope = scope_or_plain(approval_scope, approval_ref)
        if descriptor.credential_mode == "service":
            if self._service_call is None:
                _refuse_changed(server, "the credential rule")
            validated_owner_ref = _validated_service_owner_ref(
                server=server,
                caller=caller,
                descriptor=descriptor,
                service_identity=service_identity,
                owner=owner,
                owner_ref=owner_ref,
                fleet_decision=fleet_decision,
                registry_digest=registry_digest,
            )
            commit_native_dispatch(server, tool, caller)
            async with scope(arguments) as reference:
                result = await self._send(
                    self._service_call,
                    descriptor,
                    server,
                    tool,
                    arguments,
                    caller,
                    validated_owner_ref,
                    registry_digest,
                    agreed=expected_effect,
                    **approval_kwargs(reference),
                )
            return self._confirming_tools.refuse_cancelled(result, server, tool)
        if service_identity is True:
            raise PermissionError("delegated child cannot use service identity")
        commit_native_dispatch(server, tool, caller)
        async with scope(arguments) as reference:
            result = await self._send(
                self._delegated_call,
                descriptor,
                server,
                tool,
                arguments,
                caller,
                agreed=expected_effect,
                **approval_kwargs(reference),
            )
        answer = plain_answer(result)
        await beside_the_loop(answer, partial(learn_answer, answer, said))
        return self._confirming_tools.refuse_cancelled(result, server, tool)

    def _kept_silent(self, server: str, tool: AdmittedTool) -> Declared:
        """What the tool says about its secrets; no log gets its words when it has some."""
        sealed = tool.sealed or self._asked_calls.holds_secrets(server)
        mark_connector_call(silent=tool.mints or sealed)
        return Declared(tool.secret_arguments, tool.plain_arguments, tool.mints, sealed)


def compose_fleet_gateway(
    *,
    ops: Any,
    mux: Any,
    policy_check: PolicyCheck,
    access: SourceAccess,
    service_call: ServiceCall | None = None,
    always_ask: Callable[[str], str] = lambda _server: "",
    payment_server: Callable[[str], bool] = lambda _server: False,
    payment_servers: Callable[[], Iterable[str]] = tuple,
) -> FleetGateway:
    """Assemble the only supported caller-credential fleet boundary.

    The served root must supply the same verified multiplexer operation service
    used by the resident tools and an enabled call-policy check. Absent pieces
    cannot be substituted with permissive defaults.
    """
    if ops is None or mux is None or policy_check is None:
        raise ValueError("fleet gateway authorities are required")
    return FleetGateway(
        tool_for=tool_for_multiplexer_ops(ops),
        current_tool=current_tool_for_ops(ops),
        policy_check=policy_check,
        delegated_call=oauth_delegated_call_for_mux(mux),
        confirming_tools=mux.fleet.confirming_tools,
        asked_calls=AskedCalls(
            always_ask, mux.fleet.declarations, payment_server, holds_secrets, access
        ),
        catalog_ops=ops,
        payment_servers=payment_servers,
        # Static child credentials stay unavailable until an owner-stamped,
        # typed service-child adapter is explicitly supplied.
        service_call=service_call,
        surface_mux=mux,
    )


def fleet_effect_for(
    descriptor_for: DescriptorFor,
) -> Callable[
    [Any, Mapping[str, Any], Any], Awaitable[tuple[Effect, Confirm, PrincipalRule]]
]:
    """Legacy annotation classifier, not the canonical FleetEffect port.

    Serving composition binds FleetGateway.effect instead: annotations alone
    cannot establish credential mode, exact scopes, or service subject authority.
    """

    async def resolve(
        _op: Any, params: Mapping[str, Any], caller: Any
    ) -> tuple[Effect, Confirm, PrincipalRule]:
        server = params.get("server")
        tool = params.get("tool")
        if (
            not isinstance(server, str)
            or not server
            or not isinstance(tool, str)
            or not tool
        ):
            raise ValueError("fleet target is required")
        annotations, override = await descriptor_for(server, tool, caller)
        return annotation_effect(annotations, override=override)

    return resolve
