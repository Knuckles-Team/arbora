"""Served memory operations over the engine KV modality (ARBORA-OPS-R844..R847).

``memory.read``, ``memory.write``, ``memory.list`` and ``memory.delete`` map
onto EG's versioned KV methods (``KvGet``, ``KvPut``/``KvCas``, ``KvScan``,
``KvDelete``). Every call runs under the caller's own verified session, so
EG scopes each entry to the calling principal. ``scope="shared"`` selects
EG's shared namespace instead; writing or deleting there additionally needs
``kv:shared:write``.

A memory key lives at ``memory/<namespace>/<key>``: the EG namespace is
``memory`` and the EG key is ``<namespace>/<key>``, so ``memory.list`` is a
prefix scan of one namespace. Values are JSON objects; every result carries
the entry's EG version.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Literal

from pydantic import Field

from arbora.api.ops import memory_expiry
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.ops.memory_files import (
    MemoryFilesList,
    MemoryFilesRead,
    MemoryFilesSave,
)
from arbora.api.registry import ContentOrigin, Effect, FreeInRun, OpSpec
from arbora.security.run_tool_subset import asking_run_item

#: The one EG KV namespace that holds every memory entry.
EG_NAMESPACE = "memory"
#: The extra scope EG requires to write the shared namespace.
SHARED_WRITE_SCOPE = "kv:shared:write"
_NAME = r"^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}$"
_MAX_VALUE_BYTES = 262_144

#: ``run`` is the own scope of one agent run: only that run finds what it keeps there, and
#: the entry ends by itself, so it asks nobody (ARBORA-OPS-R867.14).
Scope = Literal["principal", "shared", "run"]
#: How long an entry of a run stays when the run names no end.
_KEPT_S: Mapping[str, int] = MappingProxyType({"run": 7 * 24 * 60 * 60})
#: No namespace of a caller begins with this sign.
_RUN_SPACE = "~run"

#: EG replays each KV write by its idempotency key (``OperationIdentity``),
#: so the engine owns these operations' replay.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "memory.files.save": "medulla:SyncMemorySnapshot",
        "memory.write": "medulla:KvPut/KvCas",
        "memory.delete": "medulla:KvDelete",
    }
)


class _Located(Params):
    namespace: str = Field(default="default", pattern=_NAME)
    scope: Scope = Field(
        default="principal",
        description=(
            "principal: the person's own memory, which stays; an agent run is asked about "
            "a write there. run: notes of the present agent run, which end by themselves "
            "and need no question. shared: for everybody in the installation."
        ),
    )


class MemoryKeyParams(_Located):
    key: str = Field(pattern=_NAME)


class MemoryWriteParams(MemoryKeyParams):
    value: dict[str, Any] = Field(default_factory=dict)
    #: Compare-and-set: write only when the entry is at this version
    #: (``0`` = only when absent).
    expected_version: int | None = Field(default=None, ge=0)
    #: ``open_web`` content is long-term memory only after a clean screen
    #: (ARBORA-OPS-R042.4).
    content_origin: ContentOrigin = ContentOrigin.TRUSTED
    #: The entry ends after this time and is not returned any more (ARBORA-OPS-R934).
    expires_in_s: int | None = Field(default=None, ge=1, le=31_536_000)


class MemoryListParams(_Located):
    prefix: str = Field(default="", max_length=128)
    cursor: str | None = Field(default=None, max_length=1_024)
    limit: int = Field(default=50, ge=1, le=200)


class MemoryResult(Params):
    value: dict[str, Any]


def _eg_key(namespace: str, key: str) -> str:
    return f"{namespace}/{key}"


def _space(params: Mapping[str, Any]) -> str:
    """The engine's name for the namespace; a run has its own ones."""
    named = str(params.get("namespace", "default"))
    if params.get("scope") != "run":
        return named
    from arbora.api.invoke.pipeline import OperationRefused

    item = asking_run_item()
    if not item:
        reason = "only an agent run has a memory of its own"
        raise OperationRefused("INVALID_ARGUMENT", {"field": "scope", "reason": reason})
    return f"{_RUN_SPACE}/{hashlib.sha256(item.encode()).hexdigest()[:32]}/{named}"


def _located(params: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "namespace": params.get("namespace", "default"),
        "scope": params.get("scope", "principal"),
    }


def _shared(params: Mapping[str, Any]) -> bool:
    return params.get("scope") == "shared"


def _require_shared_write(context: Any, params: Mapping[str, Any]) -> None:
    from arbora.api.invoke.pipeline import OperationRefused

    scopes: frozenset[str] = getattr(context.caller, "effective_scopes", frozenset())
    if _shared(params) and SHARED_WRITE_SCOPE not in scopes:
        raise OperationRefused(
            "SCOPE_REQUIRED", {"missing_scopes": [SHARED_WRITE_SCOPE]}
        )


def _encode(value: Mapping[str, Any]) -> bytes:
    from arbora.api.invoke.pipeline import OperationRefused

    raw = json.dumps(dict(value), sort_keys=True, separators=(",", ":")).encode()
    if len(raw) > _MAX_VALUE_BYTES:
        raise OperationRefused("INVALID_ARGUMENT", {})
    return raw


def _decode(raw: Any) -> dict[str, Any]:
    if isinstance(raw, (bytes, bytearray, memoryview)):
        try:
            value = json.loads(bytes(raw))
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {"value": value}
    return raw if isinstance(raw, dict) else {}


def _payload(result: Any) -> Any:
    return getattr(result, "payload", result)


async def _send(context: Any, method: str, params: dict[str, Any], key: str | None):
    """Send one KV method under the caller's own verified session."""
    from arbora.api.invoke.pipeline import OperationRefused
    from arbora.security.session import use_session

    engine_provider = context.services.get("engine")
    engine = engine_provider() if callable(engine_provider) else None
    if engine is None:
        raise OperationRefused("UNAVAILABLE", {"reason": "engine is not bound"})
    # The served engine routes each request to the ambient session's graph.
    routed = getattr(engine, "_session_client", None)
    client = routed() if callable(routed) else engine
    session = getattr(context.caller, "session", None)
    if session is None:
        return await client._send(method, params, None, idempotency_key=key)
    with use_session(session):
        return await client._send(method, params, None, idempotency_key=key)


async def handle_memory_read(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Read one entry; an absent key is ``found: false``, not an error."""
    key = params["key"]
    entry = _payload(
        await _send(
            context,
            "KvGet",
            {
                "namespace": EG_NAMESPACE,
                "key": _eg_key(_space(params), key),
                "shared": _shared(params),
            },
            None,
        )
    )
    return {
        "value": {
            "key": key,
            **_located(params),
            **_answer(entry, memory_expiry.now_ms(context)),
        }
    }


def _answer(entry: Any, now: int) -> dict[str, Any]:
    """What a read says about one stored entry; an ended one counts as absent."""
    absent = {"found": False, "value": {}, "version": 0, "ends_at_ms": None}
    if not _present(entry):
        return absent
    stored = _decode(entry["value"])
    if memory_expiry.ended(stored, now):
        return absent
    value, ends = memory_expiry.held(stored)
    version = int(entry.get("version", 0))
    return {"found": True, "value": value, "version": version, "ends_at_ms": ends}


def _present(entry: Any) -> bool:
    return isinstance(entry, Mapping) and "value" in entry


def _checked_value(params: Mapping[str, Any]) -> dict[str, Any]:
    from arbora.api.invoke.pipeline import OperationRefused

    value = dict(params.get("value") or {})
    if memory_expiry.reserved(value):
        raise OperationRefused("INVALID_ARGUMENT", {"field": "value"})
    return value


async def _swap(
    context: Any, target: Mapping[str, Any], expected: int, new: bytes, now: int
) -> Any:
    """Compare and set; an ended entry counts as absent, so ``0`` replaces it."""
    key = context.idempotency_key
    request = {**target, "expected_version": expected, "new": new}
    receipt = _payload(await _send(context, "KvCas", request, key))
    if expected or (isinstance(receipt, Mapping) and receipt.get("swapped")):
        return receipt
    entry = _payload(await _send(context, "KvGet", dict(target), None))
    if not _present(entry):
        return receipt
    version = int(entry.get("version", 0))
    if not memory_expiry.ended(_decode(entry["value"]), now):
        # A repeated request finds its own entry here; the engine answers it again.
        version -= 1
    if version < 1 or not key:
        return receipt
    request["expected_version"] = version
    return _payload(await _send(context, "KvCas", request, f"{key}:ended"))


async def _put(
    context: Any, target: Mapping[str, Any], expected: Any, new: bytes, now: int
) -> tuple[bool, int]:
    """Write one stored value; whether it was written, and the entry's version."""
    if expected is not None:
        receipt = await _swap(context, target, int(expected), new, now)
        swapped = bool(isinstance(receipt, Mapping) and receipt.get("swapped"))
    else:
        request = {**target, "value": new}
        receipt = _payload(
            await _send(context, "KvPut", request, context.idempotency_key)
        )
        swapped = True
    version = int(receipt.get("version", 0)) if isinstance(receipt, Mapping) else 0
    return swapped, version


async def _put_until(
    context: Any, target: Mapping[str, Any], params: Mapping[str, Any], seconds: int
) -> tuple[bool, int]:
    """Write one value that ends; a repeated request keeps the first end time."""
    value, now = _checked_value(params), memory_expiry.now_ms(context)
    mark = memory_expiry.write_mark(value, seconds, context.idempotency_key)
    entry = _payload(await _send(context, "KvGet", dict(target), None))
    if _present(entry) and memory_expiry.written_by(_decode(entry["value"]), mark):
        return True, int(entry.get("version", 0))
    new = _encode(memory_expiry.with_end(value, seconds, now, mark))
    written = await _put(context, target, params.get("expected_version"), new, now)
    await _empty_ended(context, params, now)
    return written


async def _empty_ended(context: Any, params: Mapping[str, Any], now: int) -> None:
    """Take the content out of the caller's ended entries in this namespace."""
    located = {"namespace": EG_NAMESPACE, "shared": _shared(params)}
    prefix = _eg_key(_space(params), "")
    request: dict[str, Any] = {
        **located,
        "prefix": prefix,
        "limit": memory_expiry.SWEEP_LIMIT,
    }

    async def swap(method: str, entry: dict[str, Any], key: str | None) -> Any:
        return await _send(context, method, {**located, **entry}, key)

    for _ in range(memory_expiry.SWEEP_PAGES):
        page = _payload(await _send(context, "KvScan", dict(request), None))
        if not isinstance(page, Mapping):
            return
        rows = [
            (str(row["key"]), _decode(row.get("value")), int(row.get("version", 0)))
            for row in page.get("entries", [])
        ]
        await memory_expiry.empty_ended(
            rows, now, _encode, swap, context.idempotency_key
        )
        if not page.get("next_cursor"):
            return
        request["cursor"] = page["next_cursor"]


async def handle_memory_write(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Put one entry, or compare-and-set it when ``expected_version`` is given."""
    _require_shared_write(context, params)
    key = params["key"]
    target = {
        "namespace": EG_NAMESPACE,
        "key": _eg_key(_space(params), key),
        "shared": _shared(params),
    }
    seconds = params.get("expires_in_s", _KEPT_S.get(params.get("scope", "")))
    if seconds is None:
        now, new = memory_expiry.now_ms(context), _encode(_checked_value(params))
        written = await _put(context, target, params.get("expected_version"), new, now)
    else:
        written = await _put_until(context, target, params, int(seconds))
    swapped, version = written
    return {
        "value": {
            "key": key,
            **_located(params),
            "swapped": swapped,
            "version": version,
        }
    }


def _listed(rows: list[Any], base: str, now: int) -> list[dict[str, Any]]:
    """The entries of one page without the ended ones."""
    entries = []
    for row in rows:
        stored = _decode(row.get("value")) if isinstance(row, Mapping) else None
        if stored is None or memory_expiry.ended(stored, now):
            continue
        value, ends = memory_expiry.held(stored)
        entries.append(
            {
                "key": str(row.get("key", "")).removeprefix(base),
                "value": value,
                "version": int(row.get("version", 0)),
                "ends_at_ms": ends,
            }
        )
    return entries


async def handle_memory_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """List one namespace's entries (optionally under a key prefix)."""
    base = f"{_space(params)}/"
    request: dict[str, Any] = {
        "namespace": EG_NAMESPACE,
        "prefix": base + str(params.get("prefix") or ""),
        "limit": int(params.get("limit") or 50),
        "shared": _shared(params),
    }
    if params.get("cursor"):
        request["cursor"] = params["cursor"]
    page = _payload(await _send(context, "KvScan", request, None))
    rows = page.get("entries", []) if isinstance(page, Mapping) else []
    return {
        "value": {
            **_located(params),
            "entries": _listed(rows, base, memory_expiry.now_ms(context)),
            "next_cursor": page.get("next_cursor")
            if isinstance(page, Mapping)
            else None,
        }
    }


async def handle_memory_delete(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Delete one entry; ``deleted`` reports whether it existed."""
    _require_shared_write(context, params)
    key = params["key"]
    deleted = await _send(
        context,
        "KvDelete",
        {
            "namespace": EG_NAMESPACE,
            "key": _eg_key(_space(params), key),
            "shared": _shared(params),
        },
        context.idempotency_key,
    )
    return {
        "value": {"key": key, **_located(params), "deleted": bool(_payload(deleted))}
    }


async def _decoded(result: Any, method: str, decoder: Any) -> dict[str, Any]:
    from medulla.generated._runtime import OpaqueResult

    return decoder(OpaqueResult(method, _payload(result))).model_dump(
        mode="json", exclude_none=False
    )


async def handle_memory_files_read(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Read one document head or retained revision, with its head facts."""
    from medulla.generated.graph import decode_read_memory_snapshot

    from arbora.api.ops.memory_files import own_document, shown

    request: dict[str, Any] = {"doc_id": own_document(context, params["doc_id"])}
    if params.get("revision") is not None:
        request["revision"] = params["revision"]
    result = await _send(context, "ReadMemorySnapshot", request, None)
    value = await _decoded(result, "ReadMemorySnapshot", decode_read_memory_snapshot)
    return {"value": {**value, "head": shown(context, value["head"])}}


async def handle_memory_files_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """List document heads under a prefix; the cursor passes through unchanged."""
    from medulla.generated.graph import decode_list_memory_snapshots

    from arbora.api.ops.memory_files import own_prefix, shown_page

    request: dict[str, Any] = {
        "prefix": own_prefix(context) + params.get("prefix", ""),
        "limit": min(200, max(1, int(params.get("limit", 50)))),
    }
    if params.get("cursor") is not None:
        request["cursor"] = params["cursor"]
    result = await _send(context, "ListMemorySnapshots", request, None)
    value = await _decoded(result, "ListMemorySnapshots", decode_list_memory_snapshots)
    return {"value": shown_page(context, value)}


async def handle_memory_files_save(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Submit or resolve one of the caller's documents; the engine decides."""
    from medulla.generated.graph import decode_sync_memory_snapshot

    from arbora.api.invoke.pipeline import OperationRefused
    from arbora.api.ops.memory_files import (
        digest_matches,
        own_document,
        shown,
        sync_outcome,
        sync_request,
    )

    content, digest = params.get("content"), params.get("content_digest")
    if content is not None and not digest_matches(content, digest or ""):
        raise OperationRefused("INVALID_ARGUMENT", {"field": "content_digest"})
    key = context.idempotency_key or ""
    request = sync_request(params, key, own_document(context, params["doc_id"]))
    result = await _send(context, "SyncMemorySnapshot", request, key)
    value = sync_outcome(
        await _decoded(result, "SyncMemorySnapshot", decode_sync_memory_snapshot)
    )
    if value.get("head"):
        value["head"] = shown(context, value["head"])
    return {"value": value}


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id="memory.files.read",
            summary="Read one memory file head or retained revision",
            examples=("read this memory file", "open my notes document"),
            params=MemoryFilesRead,
            result=MemoryResult,
            handler="arbora.api.ops.memory.handle_memory_files_read",
            scope="memory:read",
        ),
        build_read_op(
            op_id="memory.files.list",
            summary="List memory file heads under a prefix",
            examples=("list my memory files", "which notes documents exist"),
            params=MemoryFilesList,
            result=MemoryResult,
            handler="arbora.api.ops.memory.handle_memory_files_list",
            scope="memory:read",
        ),
        build_write_op(
            op_id="memory.files.save",
            summary="Save a memory file revision or resolve its conflict",
            examples=("save this memory file", "resolve the conflict in my notes"),
            params=MemoryFilesSave,
            result=MemoryResult,
            handler="arbora.api.ops.memory.handle_memory_files_save",
            scope="memory:write",
        ),
        build_read_op(
            op_id="memory.read",
            summary="Read one of the caller's memory entries with its version",
            examples=("read this memory key", "what did I remember about this"),
            params=MemoryKeyParams,
            result=MemoryResult,
            handler="arbora.api.ops.memory.handle_memory_read",
            scope="kv:read",
        ),
        build_read_op(
            op_id="memory.list",
            summary="List the caller's memory entries in one namespace",
            examples=("list my memories", "show remembered notes"),
            params=MemoryListParams,
            result=MemoryResult,
            handler="arbora.api.ops.memory.handle_memory_list",
            scope="kv:read",
        ),
        build_write_op(
            op_id="memory.write",
            summary="Remember one entry for the caller, optionally until an end time",
            examples=("remember this for later", "keep this note for one hour"),
            params=MemoryWriteParams,
            result=MemoryResult,
            handler="arbora.api.ops.memory.handle_memory_write",
            scope="kv:write",
            free_in_run=FreeInRun.RUN_SCOPE,
        ),
        build_write_op(
            op_id="memory.delete",
            summary="Remove one of the caller's memory entries from view; the journal can keep it",
            examples=("forget this memory", "delete this remembered note"),
            params=MemoryKeyParams,
            result=MemoryResult,
            handler="arbora.api.ops.memory.handle_memory_delete",
            scope="kv:write",
            effect=Effect.DESTRUCTIVE,
        ),
    )


specs = operations

__all__ = [
    "EG_NAMESPACE",
    "NATIVE_IDEMPOTENCY",
    "SHARED_WRITE_SCOPE",
    "MemoryKeyParams",
    "MemoryListParams",
    "MemoryResult",
    "MemoryWriteParams",
    "handle_memory_delete",
    "handle_memory_files_list",
    "handle_memory_files_read",
    "handle_memory_files_save",
    "handle_memory_list",
    "handle_memory_read",
    "handle_memory_write",
    "operations",
    "specs",
]
