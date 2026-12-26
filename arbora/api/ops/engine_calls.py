"""One engine call for composite handlers that read or write through the engine.

The caller's verified graph and claims bound every send, and an engine refusal
keeps its own code (ARBORA-OPS-R920). The engine names a refusal either in
``code`` or as the leading token of its detail (``DECISION_NOT_FOUND: ...``);
both read the engine's own vocabulary and never a message Arbora wrote.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import msgpack

from arbora.api.engine_errors import ENGINE_ERRORS
from arbora.api.engine_rights import lacked_right
from arbora.api.errors import EngineRefusal
from arbora.api.invoke.bootstrap import caller_dispatch_graph
from arbora.api.invoke.executor import ExecutionContext
from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.claims import claim_values
from arbora.core.effect_left import EngineRequestInvalid
from arbora.security.anonymous import client_scope

logger = logging.getLogger(__name__)


def refusal_code(code: str, detail: str | None) -> str:
    """The engine code a refusal carries: a named leading token wins."""
    leading = (detail or "").split(":", 1)[0].strip()
    return leading if leading in ENGINE_ERRORS else code


def decode(payload: Any) -> Any:
    """An engine result as plain data: MessagePack bytes are unpacked."""
    if isinstance(payload, (bytes, bytearray, memoryview)):
        return msgpack.unpackb(bytes(payload), raw=False)
    return payload


def node_properties(blob: Any) -> dict[str, Any]:
    """One node's properties from the engine's MessagePack blob (or an already-plain map)."""
    if isinstance(blob, Mapping):
        return dict(blob)
    if isinstance(blob, (bytes, bytearray, memoryview)):
        loaded = msgpack.unpackb(bytes(blob), raw=False)
        return loaded if isinstance(loaded, dict) else {}
    return {}


def node_rows(raw: Any) -> list[tuple[str, dict[str, Any]]]:
    """``(node id, properties)`` of each present node an engine node read answered."""
    rows: list[tuple[str, dict[str, Any]]] = []
    for row in decode(raw) or ():
        if isinstance(row, (list, tuple)) and len(row) == 2 and row[1] is not None:
            rows.append((str(row[0]), node_properties(row[1])))
    return rows


async def caller_graph(context: Any) -> str:
    """The caller's graph, also inside an operation that the service identity executes.

    ``caller_dispatch_graph`` refuses a service context, because an engine method that is
    bound to an operation runs as the caller. A send of this module is bounded by its own
    claims: the caller's, or the exact scope of a process record. So only the caller's
    session is checked here.
    """
    if isinstance(context, ExecutionContext) and context.service_identity:
        context = replace(context, service_identity=False)
    return await caller_dispatch_graph(context)


async def engine_send(
    context: Any, method: str, params: dict[str, Any], *, idempotent: bool = False
) -> Any:
    """Send one engine method as the verified caller and return plain data."""
    _require_method(method)
    graph = await caller_graph(context)
    key = context.idempotency_key if idempotent else None
    with client_scope(context.client, claim_values(context.caller.engine_claims)):
        return await send_on_client(context.client, method, params, graph, key=key)


@contextmanager
def caller_body() -> Iterator[None]:
    """Mark an engine call whose request body the caller wrote.

    The engine's client reads the body before it sends it. A body that it cannot
    read is the caller's mistake here, so the refusal is ``INVALID_ARGUMENT`` with
    the client's reason. In every other call the body is arbora's own and the same
    failure stays a fault of arbora. Nothing was sent in either case.
    """
    try:
        yield
    except EngineRequestInvalid as exc:
        reason = str(exc).rsplit("typed Request: ", 1)[-1][:300]
        raise OperationRefused("INVALID_ARGUMENT", {"reason": reason}) from exc


#: The scope the engine asks of the process identity for the records it writes.
PROCESS_SCOPE = "node:write"
#: The scope for reading such a record back: the engine shows it to its writer only.
PROCESS_READ_SCOPE = "node:read"


async def engine_send_as_process(
    context: Any,
    method: str,
    params: dict[str, Any],
    *,
    scope: str = PROCESS_SCOPE,
    idempotent: bool = False,
) -> Any:
    """Send one engine call as the process identity, whoever the caller is.

    A governance record (a receipt, a confirmation, a re-authentication, a spent mark, a
    playbook run, an approval rule) is written by the System identity only
    (MEDULLA-IDENTITY-R760.8); a person or an agent never writes one through a generic
    write. The caller's role check happens before the handler calls this.
    ``idempotent`` passes the caller's key on, bound to the caller: the engine sees one
    principal for everybody, so equal keys of two callers must not meet there.
    """
    _require_method(method)
    graph = await caller_graph(context)
    key = _key_of_caller(context) if idempotent else None
    async with process_client(context, scope) as client:
        if client is not None:
            return await send_on_client(client, method, params, graph, key=key)
    return await engine_send(context, method, params, idempotent=idempotent)


def _key_of_caller(context: Any) -> str:
    parts = (str(context.caller.principal), str(context.idempotency_key))
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


@asynccontextmanager
async def process_client(context: Any, scope: str) -> AsyncIterator[Any]:
    """The engine client of the process identity with exactly one scope.

    Some rights belong to a service alone, so the engine gives them to no person. The
    pipeline has checked the caller's own right before a handler enters this, and the
    audit event of the call names the caller. ``None`` when no process identity is bound.
    """
    runtime = getattr(getattr(context, "operation_services", None), "runtime", None)
    if runtime is not None:
        granted = getattr(runtime, "service_scopes", None)
        if granted is not None and scope not in granted:
            raise unavailable(f"the process identity does not hold {scope}")
        async with runtime.as_service(
            context.caller.tenant, required_scopes=frozenset({scope})
        ) as client:
            yield client
    elif getattr(context, "service_identity", False):
        # A service-executor operation already runs inside the process identity's claims
        # (``BoundOperationRuntime.as_service``); do not re-scope it to the caller.
        yield context.client
    else:
        yield None


async def governance_record(context: Any, node_id: str) -> dict[str, Any] | None:
    """One record that the process wrote, read back as the process.

    The engine hides a row of the process from every other reader, so a read as the
    caller answers that the record is absent. The caller of this function compares the
    record's tenant with the caller's tenant.
    """
    answer = await engine_send_as_process(
        context,
        "GetNodePropertiesBatch",
        {"node_ids": [node_id]},
        scope=PROCESS_READ_SCOPE,
    )
    return dict(node_rows(answer)).get(node_id)


async def engine_send_on(
    context: Any, method: str, params: dict[str, Any], graph: str
) -> Any:
    """Send one engine read on the named graph as the verified caller."""
    with client_scope(context.client, claim_values(context.caller.engine_claims)):
        return await send_on_client(context.client, method, params, graph, key=None)


def _require_method(method: str) -> None:
    from medulla.generated import METHOD_IDS

    if method not in METHOD_IDS:
        # A newer engine release declares the method; until it is pinned the
        # operation refuses rather than sending a method the client cannot.
        raise unavailable(f"the installed engine does not serve {method}")


#: How often a swap is sent while other writes move the graph under it.
_SWAP_ATTEMPTS = 5


async def _sent(
    send: Any, client: Any, method: str, params: Any, graph: str, key: str | None
) -> Any:
    """Send once; a ``KvCas`` that another write overtook has stored nothing: again.

    The engine answers a changed value with ``swapped: false``. ``WRITE_CONFLICT``
    only says that some other write moved the graph between its read and its commit.
    """
    from medulla import EngineResponseError

    for attempt in range(1, _SWAP_ATTEMPTS):
        try:
            return await send(client, method, params, graph, idempotency_key=key)
        except EngineResponseError as exc:
            if method != "KvCas" or exc.code != "WRITE_CONFLICT":
                raise
            await asyncio.sleep(0.01 * 2**attempt)
    return await send(client, method, params, graph, idempotency_key=key)


async def send_on_client(
    client: Any, method: str, params: dict[str, Any], graph: str, *, key: str | None
) -> Any:
    """Send one engine method on a client whose claims are already bound."""
    from medulla import EngineResponseError
    from medulla.generated import send_by_id

    _require_method(method)
    try:
        payload = await _sent(send_by_id, client, method, params, graph, key)
    except EngineResponseError as exc:
        raise _refusal(method, exc.code, exc.detail) from exc
    return decode(payload)


def _refusal(method: str, code: str, detail: str | None) -> EngineRefusal:
    """The refusal for the caller, who gets the code only; the log keeps the reason."""
    logger.warning("engine refused %s: %s %s", method, code, (detail or "")[:300])
    named = refusal_code(code, detail)
    return EngineRefusal(named, details=_refusal_details(named, detail))


def _refusal_details(code: str, detail: str | None) -> dict[str, Any]:
    """What of the engine's detail a refusal carries: the first retained cursor or a right."""
    if code == "CURSOR_EXPIRED":
        digits = "".join(ch if ch.isdigit() else " " for ch in detail or "").split()
        if digits:
            return {"first_retained_seq": int(digits[0])}
    return lacked_right(code, detail)


async def engine_graph_op(
    context: Any, method: str, op: dict[str, Any], *, idempotent: bool = False
) -> Any:
    """Send one ``{op: ...}`` engine method with the caller's graph in the op."""
    graph = await caller_graph(context)
    return await engine_send(
        context, method, {"op": {**op, "graph": graph}}, idempotent=idempotent
    )


def unavailable(reason: str) -> OperationRefused:
    """The engine answered with a shape the contract does not declare."""
    return OperationRefused("UNAVAILABLE", {"reason": reason})


def unavailable_until(reason: str, next_step: str) -> OperationRefused:
    """What is missing, and the step of a person that brings it."""
    return OperationRefused("UNAVAILABLE", {"reason": reason, "next_step": next_step})


def rfc3339(millis: int) -> str:
    """Epoch milliseconds as an RFC 3339 UTC instant."""
    moment = datetime.fromtimestamp(millis / 1000, tz=UTC)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")
