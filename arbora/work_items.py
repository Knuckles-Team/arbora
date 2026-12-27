"""Arbora seam for durable WorkItems, bound to the engine WorkItem methods.

Each verb calls one served engine method through the engine client's
``work_items`` namespace (``SubmitWorkItem``, ``GetWorkItem``,
``ClaimWorkItem``, ``RenewWorkItemLease``, ``CommitWorkItemResult``,
``DeferWorkItem``, ``CancelWorkItem``). Arbora maps arguments and results
here and nowhere else. The engine owns dedupe, leases, fencing and terminal
state; the verified session supplies the tenant and request context.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Mapping
from enum import StrEnum
from typing import Any, Literal

from arbora.core.answer_json import answer_default
from arbora.core.run_record import (
    RUN_ITEM,
    STOP_KEY,
    WAITS_KEY,
    stops_of,
    texts_of,
    times_of,
    waits_of,
)
from arbora.core.work_item_errors import (
    NativeWorkItemRequired,
    WorkItemBackendUnavailable,
)
from arbora.security.anonymous import session_context

#: The engine's spec row that owns durable WorkItem transitions.
SPEC_ROW = "MEDULLA-INGEST-WORKER-R605"

#: Statuses after which a WorkItem never transitions again.
TERMINAL_WORK_ITEM_STATUSES = frozenset(
    {"succeeded", "failed", "cancelled", "dead_letter"}
)

_MAX_TENANT_IN_FLIGHT = 4096


class TransitionRefused(Exception):
    """The engine refused an illegal work item transition (``TRANSITION_REFUSED``).

    Carries the typed fields of the owner's refusal record: ``machine``, the
    ``from_state`` the item was in, the ``event`` and the closed ``reason``
    (``MEDULLA-ORCH-VOCAB-R811.4``). Arbora owns no work item machine.
    """

    code = "TRANSITION_REFUSED"

    def __init__(self, machine: str, from_state: str, event: str, reason: str) -> None:
        super().__init__(f"{machine} refused {event!r} from {from_state!r} ({reason})")
        self.machine = machine
        self.from_state = from_state
        self.event = event
        self.reason = reason


def transition_refusal(error: Exception) -> TransitionRefused | None:
    """The typed refusal an engine error carries, or ``None`` for any other error."""
    if getattr(error, "code", None) != "TRANSITION_REFUSED":
        return None
    return TransitionRefused(
        str(getattr(error, "machine", "")),
        str(getattr(error, "from_state", "")),
        str(getattr(error, "event", "")),
        str(getattr(error, "reason", "")),
    )


def _session() -> Any:
    from arbora.security.session import current_session

    session = current_session()
    if session is None:
        raise WorkItemBackendUnavailable("a verified session is required")
    return session


def _tenant(tenant: str | None = None) -> str:
    current = str(_session().tenant)
    if tenant is not None and tenant != current:
        raise WorkItemBackendUnavailable("tenant differs from the verified session")
    return current


def _work_items(engine: Any) -> Any:
    namespace = getattr(engine, "work_items", None)
    if namespace is None:
        raise NativeWorkItemRequired("the engine client has no work_items namespace")
    return namespace


def native_owner_graph(engine: Any) -> str:
    """Read routing only from the engine that submits and claims the WorkItem."""
    graph = getattr(engine, "work_item_graph", None)
    if graph is None:
        graph = getattr(engine, "graph_name", None)
    if not isinstance(graph, str) or not graph or graph != graph.strip():
        raise NativeWorkItemRequired("native WorkItem graph binding is unavailable")
    return graph


def _now_ms(now: float | None = None) -> int:
    return int((time.time() if now is None else now) * 1000)


def _sender() -> str:
    """The principal of the current session, as part of an idempotency key."""
    return str(getattr(getattr(_session(), "actor", None), "actor_id", ""))


def _key(*parts: object) -> str:
    raw = json.dumps(
        parts, sort_keys=True, default=answer_default, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def _authority_context(claims: Mapping[str, Any], session: Any) -> dict[str, Any]:
    """Fill missing authority claims from the verified session only."""
    return {
        "auth_mode": claims.get("auth_mode", "authenticated"),
        "agent_id": claims.get("agent_id") or claims.get("principal"),
        "principal": claims.get("principal"),
        "tenant": claims.get("tenant") or getattr(session, "tenant", ""),
        "audience": claims.get("audience") or getattr(session, "audience", ""),
        "policy_version": claims.get("policy_version")
        or getattr(session, "policy_version", ""),
        "scopes": list(claims.get("scopes") or getattr(session, "scopes", ()) or ()),
    }


def typed_request_context(
    claims: Mapping[str, Any], session: Any, key: str, graph: str | None = None
) -> dict[str, Any]:
    """EG's typed ``RequestContext`` (v2) for one WorkItem request.

    ``SubmitWorkItem`` refuses the bare authority claims; this is the same
    context the effect journal sends, on the control graph that holds
    WorkItems.
    """
    if "tenant_id" in claims:
        if graph is not None and claims.get("graph") != graph:
            raise NativeWorkItemRequired("native WorkItem context graph mismatch")
        return dict(claims)  # already EG's typed context
    from arbora.api.domain.mcp_server.effect_journal import request_context
    from arbora.semantic_provisioning import CONTROL_GRAPH

    class _Graph:
        graph_name = graph if graph is not None else CONTROL_GRAPH

    return request_context(
        _authority_context(claims, session),
        _Graph(),
        key,
    )


def session_request_context(session: Any, key: str) -> dict[str, Any]:
    """The context of one WorkItem request of ``session``, also without sign-in."""
    return typed_request_context(dict(session_context(session)), session, key)


def _require_native_submission(run_id: str | None, work_item_id: str | None) -> None:
    """Refuse native ownership before admission unless the contract supports it."""
    if run_id is not None:
        from medulla.generated.models import SubmitWorkItemRequest

        from arbora.api.invoke.pipeline import OperationRefused

        if "run_id" not in SubmitWorkItemRequest.model_fields:
            raise OperationRefused(
                "UPGRADE_REQUIRED", {"capability": "native_run_owner"}
            )
        if work_item_id is not None:
            raise ValueError("native run ownership requires engine-assigned identity")


def _policy_digest(claims: Mapping[str, Any], session: Any) -> str:
    """Bind a nonempty policy digest, matching the effect journal default."""
    version = str(
        claims.get("policy_version") or getattr(session, "policy_version", "") or "none"
    )
    return hashlib.sha256(version.encode()).hexdigest()


def submit_work_item_atomic(
    engine: Any,
    *,
    kind: str,
    idempotency_key: str,
    tenant: str | None = None,
    work_item_id: str | None = None,
    run_id: str | None = None,
    queue: str = "",
    resource_class: str = "",
    fairness_group: str = "",
    payload_ref: str = "",
    max_attempts: int = 1,
    priority: int = 0,
    description: str = "",
    created_by: str = "",
    metadata: Mapping[str, Any] | None = None,
    child_input: Mapping[str, Any] | None = None,
    conversation: Mapping[str, Any] | None = None,
) -> tuple[str, bool]:
    """Submit one WorkItem (``SubmitWorkItem``); return its id and creation.

    ``child_input`` and ``conversation`` are the engine's admission fields
    (``ChildInputAdmission`` and ``ConversationTurnAdmission``).
    """
    _require_native_submission(run_id, work_item_id)
    tenant_id = _tenant(tenant)
    session = _session()
    labels = {
        "queue": queue,
        "resource_class": resource_class,
        "fairness_group": fairness_group,
        "description": description,
    }
    body = {**{k: v for k, v in labels.items() if v}, **dict(metadata or {})}
    command_digest = _key(tenant_id, kind, work_item_id, payload_ref, body)
    if run_id is not None:
        command_digest = _key(command_digest, run_id)
    claims = dict(session_context(session))
    context = typed_request_context(
        claims,
        session,
        idempotency_key,
        native_owner_graph(engine) if run_id is not None else None,
    )
    request = {
        "schema_version": "1",
        "context": context,
        "work_item_id": work_item_id,
        "idempotency_key": idempotency_key,
        "command_digest": command_digest,
        "kind": kind,
        "priority": int(priority),
        "depends_on": [],
        "input_ref": payload_ref or f"arbora-work-item:{command_digest}",
        "policy_digest": _policy_digest(claims, session),
        "catalog_digest": command_digest,
        "model_digest": "none",
        "max_attempts": int(max_attempts),
        "deadline_unix": None,
        "metadata": body,
        "provenance_refs": [created_by] if created_by else [],
        "max_tenant_in_flight": _MAX_TENANT_IN_FLIGHT,
    }
    if run_id is not None:
        request["run_id"] = run_id
    for name, admission in (
        ("child_input", child_input),
        ("conversation", conversation),
    ):
        if admission is not None:
            request[name] = dict(admission)
    if run_id is not None:
        from arbora.native_run_admission import submit

        return submit(_work_items(engine), request)
    return _submit_request(engine, request, run_id)


def _submit_request(
    engine: Any, request: dict[str, Any], run_id: str | None
) -> tuple[str, bool]:
    """Translate an older producer's native-owner refusal without fallback."""
    try:
        result = _work_items(engine).submit(request)
    except ValueError as exc:
        if run_id is not None and "unsupported fields: run_id" in str(exc):
            from arbora.api.invoke.pipeline import OperationRefused

            raise OperationRefused(
                "UPGRADE_REQUIRED", {"capability": "native_run_owner"}
            ) from exc
        raise
    return str(result["work_item_id"]), bool(result["created"])


def get_work_item(
    engine: Any, item_id: str, *, submitter: bool = False
) -> dict[str, Any] | None:
    """Read the caller's view of one WorkItem (``GetWorkItem``), with who submitted it."""
    told = _given(include_submitter=submitter)
    return _work_items(engine).get(tenant=_tenant(), work_item_id=item_id, **told)


def _given(**asked: Any) -> dict[str, Any]:
    """The fields of a request that say something; the others are left out."""
    return {name: value for name, value in asked.items() if value}


def claim_specific(
    engine: Any,
    item_id: str,
    *,
    token: str,
    lease_ttl_s: float,
    now: float | None = None,
    submitter: str = "",
) -> dict[str, Any] | None:
    """Lease one WorkItem (``ClaimWorkItem``); ``None`` when not granted.

    With ``submitter`` the engine refuses an item that somebody else submitted.
    """
    tenant_id = _tenant()
    answer = _work_items(engine).claim(
        {
            "schema_version": "1",
            "tenant_ref": tenant_id,
            "work_item_id": item_id,
            "queue_ref": None,
            "resource_class": None,
            "fairness_group": None,
            "worker_ref": token,
            "now_ms": _now_ms(now),
            "lease_ms": max(1, int(lease_ttl_s * 1000)),
            "max_tenant_in_flight": _MAX_TENANT_IN_FLIGHT,
            **_given(expected_submitter=submitter),
        }
    )
    if not answer.get("claimed"):
        return None
    return {**answer, "tenant": tenant_id}


def _fence(claim: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "tenant": _tenant(claim.get("tenant")),
        "worker_id": str(claim.get("lease_holder_ref", "")),
        "lease_epoch": int(claim.get("lease_epoch", 0)),
        "fencing_token": int(claim.get("fencing_token", 0)),
    }


def heartbeat(
    engine: Any, item_id: str, claim: Mapping[str, Any], *, lease_ttl_s: float
) -> bool:
    """Renew a held lease (``RenewWorkItemLease``)."""
    return renewal(engine, item_id, claim, lease_ttl_s=lease_ttl_s) != "lost"


def renewal(
    engine: Any, item_id: str, claim: Mapping[str, Any], *, lease_ttl_s: float
) -> str:
    """Renew a held lease: ``held``, ``cancelled`` when somebody asked to stop, or ``lost``."""
    result = _work_items(engine).renew(
        work_item_id=item_id,
        now_ms=_now_ms(),
        lease_ms=max(1, int(lease_ttl_s * 1000)),
        **_fence(claim),
    )
    if not result.get("renewed"):
        return "lost"
    return "cancelled" if result.get("cancel_requested") else "held"


def mark_effect_started(
    engine: Any,
    item_id: str,
    claim: Mapping[str, Any],
    *,
    expected_revision: int,
) -> dict[str, Any]:
    """Record under the live claim that an external effect starts
    (``MarkWorkItemEffectStarted``, MEDULLA-DURABLE-KERNEL-R820.3)."""
    return _work_items(engine).mark_effect_started(
        work_item_id=item_id, expected_revision=expected_revision, **_fence(claim)
    )


#: The outcomes that a worker may ask for.
type RequestedOutcome = Literal["succeeded", "failed", "cancelled"]


class CommitResult(StrEnum):
    """What became of a commit; an answer of the engine outside this set is refused."""

    COMMITTED = "committed"
    NOOP = "noop"
    MISSING = "missing"
    FENCED = "fenced"
    RETRY_SCHEDULED = "retry_scheduled"
    DEAD_LETTER = "dead_letter"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


def commit_result(
    engine: Any,
    item_id: str,
    claim: Mapping[str, Any],
    *,
    outcome: RequestedOutcome,
    result_ref: str | None = None,
    error_ref: str | None = None,
    retryable: bool = False,
    run_completion: Mapping[str, Any] | None = None,
    now: float | None = None,
) -> CommitResult:
    """Commit an outcome (``CommitWorkItemResult``).

    Return ``committed`` when the requested outcome applied, ``noop`` when the
    WorkItem was already terminal, and the engine status otherwise. ``now`` is the
    caller's clock: whoever sends the same end again sends the same time, else the engine
    takes it for another request under the key of the first.
    """
    completion = {}
    if run_completion is not None:
        from medulla.generated.models import RunCompletionInput

        completion["run_completion"] = RunCompletionInput.model_validate_json(
            json.dumps(dict(run_completion)), strict=True
        ).model_dump(mode="json", exclude_none=True)
    fence = _fence(claim)
    try:
        result = _work_items(engine).commit_result(
            work_item_id=item_id,
            idempotency_key=_key("commit", item_id, fence["fencing_token"], outcome),
            outcome=outcome,
            now_ms=_now_ms(now),
            result_ref=result_ref,
            error_ref=error_ref,
            retryable=retryable,
            **completion,
            **fence,
        )
    except Exception as exc:
        refusal = transition_refusal(exc)
        if refusal is None:
            raise
        if refusal.reason == "terminal_state":
            return CommitResult.NOOP
        raise refusal from exc
    status = CommitResult(result.get("outcome"))
    return CommitResult.COMMITTED if status == outcome else status


def defer_work_item(
    engine: Any,
    item_id: str,
    claim: Mapping[str, Any],
    *,
    next_retry_at: float,
    reason_ref: str | None = None,
    now: float | None = None,
) -> bool:
    """Return a held WorkItem to ``ready`` (``DeferWorkItem``).

    ``now`` is the caller's clock: a worker on an injected clock defers against
    that clock, not the wall clock.
    """
    fence = _fence(claim)
    # One clock read: a caller's "retry now" is already past when a second read is taken,
    # and the engine refuses a retry time before ``now_ms``.
    now_ms = _now_ms(now)
    result = _work_items(engine).defer(
        work_item_id=item_id,
        idempotency_key=_key("defer", item_id, fence["fencing_token"]),
        next_retry_at_ms=max(_now_ms(next_retry_at), now_ms),
        now_ms=now_ms,
        reason_ref=reason_ref,
        **fence,
    )
    return result.get("status") == "deferred"


def cancel_work_item(
    engine: Any,
    item_id: str,
    *,
    reason: str | None = None,
    now: float | None = None,
) -> bool:
    """Cancel a pending WorkItem (``CancelWorkItem``); ``now`` is the caller's clock."""
    return request_cancel(engine, item_id, reason=reason, now=now) == "cancelled"


def request_cancel(
    engine: Any,
    item_id: str,
    *,
    reason: str | None = None,
    now: float | None = None,
) -> str:
    """The engine's answer to a cancel (``CancelWorkItem``).

    ``in_flight`` means that a worker holds the item: the engine noted the request, and
    the worker reads it with its next renewal.
    """
    at = _now_ms(now)
    result = _work_items(engine).cancel(
        tenant=_tenant(),
        work_item_id=item_id,
        # Two people who cancel one item send two requests; the engine compares them. So
        # do two stops of one person: the later one ends a run whose lease is over.
        idempotency_key=_key("cancel", item_id, _sender(), at),
        now_ms=at,
        reason_ref=reason,
    )
    return str(result.get("outcome") or "")


def list_work_items(
    engine: Any, *, kind: str, cursor: str | None = None, limit: int = 100
) -> dict[str, Any]:
    """List one bounded page of the caller's WorkItems of one kind."""
    return _work_items(engine).list(
        tenant=_tenant(), kind=kind, cursor=cursor, limit=limit
    )


def cas_work_item_metadata(
    engine: Any,
    item: Mapping[str, Any],
    *,
    metadata: Mapping[str, Any],
    claim: Mapping[str, Any] | None = None,
) -> bool:
    """Replace the item's metadata only if it is unchanged (``CasWorkItemMetadata``).

    ``item`` is the record the caller read; the engine compares its metadata and
    status. With ``claim`` the write is also fenced by the live lease, so a
    writer whose lease was lost or reclaimed loses. Returns ``True`` when applied.
    """
    fence = {} if claim is None else _fence(claim)
    result = _work_items(engine).cas_metadata(
        tenant=_tenant(),
        work_item_id=str(item["work_item_id"]),
        expected_status=[str(item.get("status"))],
        now_ms=_now_ms(),
        expected_metadata=dict(item.get("metadata") or {}),
        set_metadata=dict(metadata),
        **(
            {
                "expected_lease": {
                    "worker_ref": fence["worker_id"],
                    "lease_epoch": fence["lease_epoch"],
                    "fencing_token": fence["fencing_token"],
                }
            }
            if claim is not None
            else {}
        ),
    )
    return result.get("outcome") == "applied"


#: How long a worker holds a run without renewing. A run whose arbora died ends after it.
RUN_HOLD_SECONDS = 120.0
#: One claim to work on a run, one to end it when that worker died, and one for each time
#: that a person resumes it after a restart in a pause (ARBORA-CAPACITY-R756.2).
RUN_CLAIMS = 100
#: Set in a claim whose run begins anew: what an earlier claim had kept does not count.
BEGINS_ANEW = "begins_anew"
#: The metadata key of the durable pauses of a tree of runs (ARBORA-CAPACITY-R756.1). It
#: stands on the WorkItem of the first run and says since when which run is paused.
PAUSE_KEY = "arbora_paused_runs"
#: When the last pause of each run ended. A run that was not renewed since then was still
#: held in that pause when its arbora died.
PAUSE_END_KEY = "arbora_resumed_runs"
#: Until when a worker held the first run when its own last pause ended. A later end means
#: that a worker renewed it afterwards, however long a hold is now.
PAUSE_HOLD_KEY = "arbora_resumed_hold"
#: The calls that the person of a run said no to (ARBORA-PTE-R005.2): a digest of the call
#: to the id of its question. Only the holder of the run writes it.
REFUSED_KEY = "arbora_refused_calls"
#: How many times a pause write retries when the item's metadata changed under it.
_PAUSE_ATTEMPTS = 3


def pauses_of(first: Mapping[str, Any]) -> dict[str, int]:
    """The pauses of a tree, from the WorkItem of its first run: item id to its start."""
    return times_of(first, PAUSE_KEY)


def run_id_of(item: Mapping[str, Any]) -> str:
    """The id of the run of an item, which its record names or its own id holds."""
    kept = (item.get("metadata") or {}).get("a2a_run_id")
    return str(kept or str(item.get("work_item_id") or "").removeprefix(RUN_ITEM))


def pause_ends_of(first: Mapping[str, Any]) -> dict[str, int]:
    """When the last pause of each run of a tree ended, from the same record."""
    return times_of(first, PAUSE_END_KEY)


def held_at_resume(first: Mapping[str, Any]) -> int | None:
    """Until when the first run was held when its own last pause ended, or ``None``."""
    return times_of(first, PAUSE_HOLD_KEY).get(str(first.get("work_item_id") or ""))


def refused_of(item: Mapping[str, Any]) -> dict[str, str]:
    """The calls that the person of a run said no to, with the question of each."""
    return texts_of(item, REFUSED_KEY)


def paused_at(first: Mapping[str, Any], item_id: str = "") -> int | None:
    """When a run of the tree of ``first`` was paused, or ``None`` when it was not.

    Without ``item_id`` the first run itself is meant.
    """
    return pauses_of(first).get(item_id or str(first.get("work_item_id") or ""))


def _with_note(
    first: Mapping[str, Any], key: str, item_id: str, noted: bool
) -> dict[str, Any] | None:
    """The metadata with the note set or cleared, or ``None`` when already so."""
    notes = times_of(first, key)
    if (item_id in notes) == noted:
        return None
    metadata = {**(first.get("metadata") or {}), key: notes}
    if noted:
        notes[item_id] = _now_ms()
    else:
        del notes[item_id]
        metadata |= _end_of_pause(first, item_id)
    return metadata


def _end_of_pause(first: Mapping[str, Any], item_id: str) -> dict[str, Any]:
    """When a pause ends, and for the first run itself until when it is held now."""
    ends = {PAUSE_END_KEY: {**pause_ends_of(first), item_id: _now_ms()}}
    if item_id != first.get("work_item_id"):
        return ends
    return {**ends, PAUSE_HOLD_KEY: {item_id: first.get("lease_expires_at_ms")}}


def write_pause(engine: Any, first_id: str, *, paused: bool, item_id: str = "") -> bool:
    """Set or clear the durable pause of a run; ``True`` when it ends so.

    ``first_id`` is the WorkItem of the first run of the tree, which keeps the pauses of
    all its runs; ``item_id`` is the paused one, the first run itself when it is left out.
    The pause is written with the engine's compare-and-set, so every replica and every
    restart sees one record. A write that loses to a concurrent metadata change reads
    again and retries; a first run that left ``leased``/``running`` (it ended) answers
    ``False``. A pause means something only while the run is held; an item that goes back
    to ``ready`` for a retry keeps the record, so it is paused again once it is held.
    """
    return _write_note(engine, first_id, PAUSE_KEY, item_id or first_id, paused)


def note_stop(engine: Any, first_id: str, *, item_id: str = "") -> bool:
    """Note on the first run that a run of its tree was asked to stop; never taken back.

    The engine tells a cancel only with the next renewal of the lease. A run reads the
    record of the first run before each step anyway, so with the note a process that
    works on it elsewhere learns of the stop there.
    """
    return _write_note(engine, first_id, STOP_KEY, item_id or first_id, True)


def owner_ref_of(item: Mapping[str, Any] | None) -> str:
    """Whose run ``item`` is; empty for an item that is no run of a person."""
    return str(((item or {}).get("metadata") or {}).get("a2a_owner_ref") or "")


def own_runs(engine: Any) -> Any:
    """The records of the runs that the caller controls, through the process of arbora.

    Only the process may write to the record of a run, or read when its hold ends.
    """
    notes = getattr(engine, "run_notes", None)
    return engine if notes is None else notes()


def _write_note(
    engine: Any, first_id: str, key: str, item_id: str, noted: bool
) -> bool:
    engine = own_runs(engine)
    for _ in range(_PAUSE_ATTEMPTS):
        first = get_work_item(engine, first_id)
        if first is None or first.get("status") not in ("leased", "running"):
            return False
        metadata = _with_note(first, key, item_id, noted)
        if metadata is None or cas_work_item_metadata(engine, first, metadata=metadata):
            return True
    raise RuntimeError("the record of the first run changed under every attempt")


def set_priority_bucket(engine: Any, item_id: str, *, bucket: int) -> bool:
    """Set a not-yet-terminal WorkItem's priority bucket (``CasWorkItemMetadata``)."""
    item = get_work_item(engine, item_id)
    if item is None:
        return False
    result = _work_items(engine).cas_metadata(
        tenant=_tenant(),
        work_item_id=item_id,
        expected_status=[str(item.get("status"))],
        now_ms=_now_ms(),
        set_prio_bucket=int(bucket),
        idempotency_key=_key("prioritize", item_id, bucket),
    )
    return bool(result.get("applied", result.get("swapped", True)))


__all__ = [
    "waits_of",
    "WAITS_KEY",
    "SPEC_ROW",
    "BEGINS_ANEW",
    "PAUSE_END_KEY",
    "PAUSE_HOLD_KEY",
    "PAUSE_KEY",
    "STOP_KEY",
    "RUN_CLAIMS",
    "RUN_ITEM",
    "RUN_HOLD_SECONDS",
    "cas_work_item_metadata",
    "paused_at",
    "note_stop",
    "own_runs",
    "owner_ref_of",
    "pause_ends_of",
    "pauses_of",
    "stops_of",
    "write_pause",
    "list_work_items",
    "set_priority_bucket",
    "TERMINAL_WORK_ITEM_STATUSES",
    "cancel_work_item",
    "claim_specific",
    "commit_result",
    "defer_work_item",
    "get_work_item",
    "heartbeat",
    "native_owner_graph",
    "renewal",
    "run_id_of",
    "submit_work_item_atomic",
]
