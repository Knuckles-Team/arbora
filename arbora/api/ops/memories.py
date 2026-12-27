"""What arbora's agents remember of a person (ARBORA-FLEET-R170.6, .7, .9, .15).

Each memory is one record of the engine, which owns the rights, the author and the search.
The owner is always the person. The author is the person, or the agent and run that the
engine reads from the delegation of the run; no argument names one. Arbora keeps no copy.
Only the switch of the person and the mark that they read the notice are stored beside it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, cast

from pydantic import Field

from arbora.api.errors import EngineRefusal
from arbora.api.invoke.approved_work import as_the_run
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import memory_expiry
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.ops.engine_calls import (
    caller_graph,
    decode,
    engine_send,
    node_rows,
    rfc3339,
    send_on_client,
    unavailable,
)
from arbora.api.ops.memory import _decode, _encode, _payload, _send
from arbora.api.ops.ontology_objects import _Statement
from arbora.api.registry import (
    Effect,
    FreeInRun,
    OpSpec,
    OwnThing,
    PrincipalRule,
)
from arbora.core.call_secrets import current_secrets
from arbora.core.kept_text import DELETED
from arbora.core.memory_bounds import MemoryBounds
from arbora.core.run_sources import RunSources, current_sources
from arbora.ecosystem.brief import tokens_of
from arbora.ecosystem.memory_rules import NOTICE, foreign_sources, text_refusal
from arbora.run_origin import in_agent_run

__all__ = [
    "NAMESPACE",
    "NATIVE_IDEMPOTENCY",
    "RECALL_OP",
    "RECORD_OP",
    "operations",
    "specs",
]

READ_SCOPE = "kg:read"
WRITE_SCOPE = "kg:write"
RECALL_OP = "memories.recall"
RECORD_OP = "memories.record"
#: Where the switch and the mark of one person stand, beside no memory.
NAMESPACE = "memories"
_ENABLED, _NOTICED = "enabled", "noticed"
_LABEL = "SemanticMemory"
#: The topic of a result that an agent kept by itself.
_RESULT = "result"
_LONGEST = 2_000
_MOST_WORDS = 4_000
_Id = Field(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9:._-]+$")
_Text = Field(min_length=1, max_length=_LONGEST)
#: The engine replays each write by its key.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "memories.keep": "medulla:MemoryRemember",
        "memories.correct": "medulla:MemoryRemember/RemoveNode",
        "memories.delete": "medulla:RemoveNode",
        "memories.switch": "medulla:KvPut",
        RECORD_OP: "medulla:MemoryRemember",
    }
)


class RecallParams(Params):
    request: str = Field(min_length=1, max_length=16_384)
    entries: int | None = Field(default=None, ge=1, le=50)
    tokens: int | None = Field(default=None, ge=50, le=8_000)


class ListParams(Params):
    cursor: str | None = Field(default=None, pattern=r"^[0-9]{1,6}$")
    limit: int = Field(default=50, ge=1, le=100)


class KeepParams(Params):
    text: str = _Text


class CorrectParams(Params):
    memory_id: str = _Id
    text: str = _Text


class DeleteParams(Params):
    memory_id: str = _Id


class SwitchParams(Params):
    enabled: bool


class RecordParams(Params):
    request: str = Field(max_length=16_384)
    result: str = Field(max_length=1_048_576)
    #: Why the host keeps nothing of this run, or empty.
    unfit: str = Field(default="", max_length=200)


class MemoriesResult(Params):
    value: dict[str, Any]


def _refused(reason: str, sentence: str) -> OperationRefused:
    """A refusal with its fixed name and the sentence that the person reads."""
    return OperationRefused("POLICY_DENIED", {"reason": reason, "next_step": sentence})


def _bounds(context: Any) -> MemoryBounds:
    return cast(MemoryBounds, context.services["config"].memory)


# The switch and the notice ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _State:
    enabled: bool
    noticed: bool


async def _flag(context: Any, key: str) -> Any:
    where = {"namespace": NAMESPACE, "key": key, "shared": False}
    entry = _payload(await _send(context, "KvGet", where, None))
    found = isinstance(entry, Mapping) and "value" in entry
    return _decode(entry["value"]).get("on") if found else None


async def _set_flag(context: Any, key: str, value: bool) -> None:
    where = {"namespace": NAMESPACE, "key": key, "shared": False}
    sent = {**where, "value": _encode({"on": value})}
    await _send(context, "KvPut", sent, _key(context, key))


async def _state(context: Any) -> _State:
    return _State(
        enabled=await _flag(context, _ENABLED) is not False,
        noticed=await _flag(context, _NOTICED) is True,
    )


def _require_person(context: Any) -> None:
    if context.caller.principal_kind == "service":
        raise _refused("no_person", "A memory belongs to a person, not to a service.")


def _off(context: Any, state: _State) -> str:
    """Who switched the memory off, or empty."""
    if not _bounds(context).enabled:
        return "The memory is switched off in this installation."
    return "" if state.enabled else "You switched the memory off. Use memories.switch."


async def _in_use(context: Any) -> _State:
    """The state of the person's memory, where it is switched on."""
    _require_person(context)
    state = await _state(context)
    if off := _off(context, state):
        raise _refused("memory_off", off)
    return state


# The engine ---------------------------------------------------------------------------


def _key(context: Any, part: str) -> str:
    """A key of its own for each write of one call."""
    seed = f"{context.idempotency_key}\0{part}"
    return hashlib.sha256(seed.encode()).hexdigest()


def _new_id(context: Any) -> str:
    seed = f"{context.caller.tenant}\0{context.caller.principal}"
    named = f"{seed}\0{context.idempotency_key}"
    return "m-" + hashlib.sha256(named.encode()).hexdigest()[:32]


def _without_sign_in(context: Any) -> bool:
    return context.caller.engine_claims.get("auth_mode") == "none"


@asynccontextmanager
async def _stated(context: Any, run: RunSources) -> AsyncIterator[Any]:
    """A client that states the run: without sign-in no delegation names the author."""
    provider = context.services.get("engine")
    pool = getattr(provider() if callable(provider) else None, "pool", None)
    if pool is None:
        raise unavailable("engine is not bound")
    graph = await caller_graph(context)
    stated = {"agent": run.agent[:128] or "agent", "run_id": run.run_id[:128]}
    async with pool.stated_run(graph, stated) as client:
        yield client, graph


async def _write(context: Any, method: str, params: dict[str, Any], part: str) -> Any:
    """One write whose author the engine takes from the run, never from an argument.

    A call that its person approved works outside of the delegation of the run. A yes to
    the words does not make the person their author, so this write goes back into it.
    """
    with as_the_run(context.caller, None) as caller:
        return await _write_as(replace(context, caller=caller), method, params, part)


async def _write_as(
    context: Any, method: str, params: dict[str, Any], part: str
) -> Any:
    run = current_sources()
    if in_agent_run() and run is None:
        raise _refused("author_unknown", "Nobody can say which agent writes here.")
    key = _key(context, part)
    if run is not None and _without_sign_in(context):
        async with _stated(context, run) as (client, graph):
            return await send_on_client(client, method, params, graph, key=key)
    keyed = replace(context, idempotency_key=key)
    return await engine_send(keyed, method, params, idempotent=True)


async def _meaning(context: Any, text: str) -> list[float]:
    """``text`` as the vector of the embedding model that the engine serves."""
    literal = "'" + text[:_MOST_WORDS].replace("\0", " ").replace("'", "''") + "'"
    query = {"query": f"SELECT medulla_embed({literal}) AS v", "params_msgpack": b""}
    try:
        answer = await engine_send(context, "Sql", query)
        cells = decode(bytes(answer["rows"][0]))
    except EngineRefusal as refusal:
        if refusal.code == "ACCESS_DENIED":
            raise
        raise _no_model() from refusal
    except (IndexError, KeyError, TypeError, ValueError) as fault:
        raise _no_model() from fault
    if not (isinstance(cells, list) and cells and isinstance(cells[0], list)):
        raise _no_model()
    return [float(number) for number in cells[0]]


def _no_model() -> OperationRefused:
    return OperationRefused(
        "UNAVAILABLE",
        {
            "reason": "no embedding model answers",
            "next_step": "Memories are found by meaning. The operator has to serve an embedding model.",
        },
    )


async def _remember(context: Any, text: str, topic: str, replaces: str = "") -> str:
    memory_id = _new_id(context)
    record = {
        "memory_id": memory_id,
        "tenant": str(context.caller.tenant),
        "kind": "episode" if topic == _RESULT else "fact",
        "tier": "semantic",
        "text": text,
        "timestamp_ms": memory_expiry.now_ms(context),
        "topics": [topic],
        "importance": 1.0,
    }
    links = [{"relation": "replaces", "target": replaces}] if replaces else []
    request = {
        "record": record,
        "embedding": await _meaning(context, text),
        "links": links,
    }
    await _write(context, "MemoryRemember", {"request": request}, "remember")
    return memory_id


async def _own_nodes(context: Any, where: Mapping[str, Any], page: str) -> list[Any]:
    """``(node id, properties)`` of the person's own memories, the newest first."""
    statement = _Statement()
    own = {**where, "forgotten": False}
    # Without sign-in the store knows one local person and has no other owner's data.
    if not _without_sign_in(context):
        own["_owner_id"] = str(context.caller.principal)
    text = f"MATCH (:{_LABEL}){statement.where(own)}"
    text += f" |> ORDER BY timestamp_ms DESC{page}"
    answer = await engine_send(context, "Uql", statement.request(text))
    body = answer.get("Rows") if isinstance(answer, Mapping) else None
    rows = body.get("rows") if isinstance(body, Mapping) else None
    if not isinstance(rows, list):
        raise unavailable("the engine answered a query with an unknown shape")
    ids = [str(row["id"]) for row in rows]
    if not ids:
        return []
    read = await engine_send(context, "GetNodePropertiesBatch", {"node_ids": ids})
    found = dict(node_rows(read))
    return [(node, found[node]) for node in ids if node in found]


async def _node_of(context: Any, memory_id: str) -> str:
    found = await _own_nodes(context, {"memory_id": memory_id}, " |> LIMIT 1")
    if not found:
        raise OperationRefused("NOT_FOUND", {"field": "memory_id"})
    return str(found[0][0])


# What a memory looks like -------------------------------------------------------------


def _author(kind: Any, agent: Any, run_id: Any, *, stated: bool) -> dict[str, Any]:
    if kind == "agent":
        named = {"kind": "agent", "agent": agent, "run_id": run_id}
        return {**named, "verified": not stated}
    if kind == "person":
        return {"kind": "person"}
    return {"kind": "unknown"}


def _entry(record: Mapping[str, Any], author: Mapping[str, Any]) -> dict[str, Any]:
    result = _RESULT in (record.get("topics") or ())
    return {
        "memory_id": str(record["memory_id"]),
        "author": dict(author),
        "time": rfc3339(int(record.get("timestamp_ms") or 0)),
        "about": "result of a run" if result else "statement",
        "text": str(record["text"]),
    }


def _listed(context: Any, props: Mapping[str, Any]) -> dict[str, Any]:
    author = _author(
        props.get("_author_kind"),
        props.get("_author_agent"),
        props.get("_author_run"),
        stated=_without_sign_in(context),
    )
    return _entry(props, author)


def _recalled(hit: Mapping[str, Any]) -> dict[str, Any]:
    said = hit.get("author") or {}
    stated = bool(said.get("stated"))
    author = _author(
        said.get("kind"), said.get("agent"), said.get("run_id"), stated=stated
    )
    return _entry(hit["record"], author)


def _fitting(
    entries: list[dict[str, Any]], most: int, tokens: int
) -> list[dict[str, Any]]:
    """The nearest ones within both bounds, statements of the person first."""
    kept, room = [], tokens
    for entry in entries[:most]:
        room -= tokens_of(json.dumps(entry, ensure_ascii=False))
        if room < 0:
            break
        kept.append(entry)
    return sorted(kept, key=lambda entry: entry["author"]["kind"] != "person")


# The operations -----------------------------------------------------------------------


async def handle_recall(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The memories of the caller that are nearest to the request by meaning."""
    _require_person(context)
    state = await _state(context)
    if off := _off(context, state):
        return {"value": {"memories": [], "off": off}}
    most = params["entries"] or _bounds(context).entries
    tokens = params["tokens"] or _bounds(context).tokens
    request = {
        "query_embedding": await _meaning(context, params["request"]),
        "keywords": [],
        "tiers": ["semantic"],
        "budget": tokens,
    }
    answer = await engine_send(context, "MemoryRecall", {"request": request})
    found = [_recalled(hit) for hit in answer["hits"]]
    value = {"memories": _fitting(found, most, tokens)}
    return {"value": value | ({} if state.noticed else {"notice": NOTICE})}


async def handle_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The caller's own memories, also while the memory is switched off."""
    _require_person(context)
    skip, limit = int(params["cursor"] or 0), int(params["limit"])
    found = await _own_nodes(context, {}, f" |> SKIP {skip} |> LIMIT {limit + 1}")
    state = await _state(context)
    installed = _bounds(context).enabled
    return {
        "value": {
            "memories": [_listed(context, props) for _, props in found[:limit]],
            "next_cursor": str(skip + limit) if len(found) > limit else None,
            "enabled": state.enabled and installed,
            "about": NOTICE,
        }
    }


def _require_fit_text(text: str) -> None:
    if why := text_refusal(text):
        raise _refused("not_for_the_memory", why)


def _run_refusal(context: Any, run: RunSources) -> str:
    """Why nothing that this run read may be kept, or empty."""
    if not run.known:
        return "This run was taken up again. Say it in a new message."
    if not current_secrets().empty or getattr(run.folder, "after_secrets", False):
        return "This run has read a secret. Say it in a new message."
    named = _bounds(context).connectors
    if foreign_sources(run.names, named):
        return "This run read data that is not remembered. Say it in a new message."
    return ""


def _require_fit_run(context: Any) -> None:
    run = current_sources()
    if run is not None and (why := _run_refusal(context, run)):
        raise _refused("run_read_protected_data", why)


async def _notice_first(context: Any) -> dict[str, Any]:
    """The notice instead of the first memory. A run shows it below its answer."""
    if current_sources() is None:
        await _set_flag(context, _NOTICED, True)
    return {"value": {"kept": False, "notice": NOTICE, "next_step": "send it again"}}


async def handle_keep(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Keep what the person states or asks to keep."""
    state = await _in_use(context)
    _require_fit_text(params["text"])
    _require_fit_run(context)
    if not state.noticed:
        return await _notice_first(context)
    memory_id = await _remember(context, params["text"], "statement")
    return {"value": {"kept": True, "memory_id": memory_id}}


async def handle_correct(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Keep the new text in the place of an own memory, then remove the old one."""
    await _in_use(context)
    _require_fit_text(params["text"])
    _require_fit_run(context)
    node = await _node_of(context, params["memory_id"])
    memory_id = await _remember(context, params["text"], "statement", replaces=node)
    await _write(context, "RemoveNode", {"node_id": node}, "remove")
    return {"value": {"memory_id": memory_id, "earlier_text": DELETED}}


async def handle_delete(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Remove one own memory from the store's data, its vectors and its searches."""
    _require_person(context)
    node = await _node_of(context, params["memory_id"])
    await _write(context, "RemoveNode", {"node_id": node}, "remove")
    return {"value": {"deleted": params["memory_id"], "afterwards": DELETED}}


async def handle_switch(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Switch the caller's memory on or off for every run from now on."""
    _require_person(context)
    await _set_flag(context, _ENABLED, params["enabled"])
    kept = "What is there stays until you delete it."
    return {"value": {"enabled": params["enabled"], "afterwards": kept}}


def _short(text: str, most: int) -> str:
    plain = " ".join(text.split())
    return plain if len(plain) <= most else plain[: most - 1] + "…"


def _unkept(why: str) -> dict[str, Any]:
    return {"value": {"kept": False, "why": why}}


async def handle_record(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Keep the short result of the run that ends here, where nothing speaks against it."""
    _require_person(context)
    state, run = await _state(context), current_sources()
    if off := _off(context, state):
        return _unkept(off)
    if run is None:
        return _unkept("the sources of this run are not known")
    if not state.noticed:
        if run.notice:
            await _set_flag(context, _NOTICED, True)
        return _unkept("the person reads the notice first")
    said = f"{params['request']}\n{params['result']}"
    why = params["unfit"] or _run_refusal(context, run) or text_refusal(said)
    if why:
        return _unkept(why)
    asked, result = _short(params["request"], 300), _short(params["result"], 700)
    text = f"Asked: {asked}\nResult: {result}"
    return {
        "value": {"kept": True, "memory_id": await _remember(context, text, _RESULT)}
    }


def operations() -> tuple[OpSpec, ...]:
    h = f"{__name__}.handle_"

    def read(op_id: str, summary: str, example: str, model: Any, name: str) -> OpSpec:
        return build_read_op(
            op_id=op_id,
            summary=summary,
            examples=(example,),
            params=model,
            result=MemoriesResult,
            handler=h + name,
            scope=READ_SCOPE,
        )

    # Of the verb ``act``: the agents of arbora have it, and few have another one.
    def write(
        op_id: str, summary: str, example: str, model: Any, name: str, **more: Any
    ) -> OpSpec:
        return build_write_op(
            **{"scope": WRITE_SCOPE, **more},
            op_id=op_id,
            summary=summary,
            examples=(example,),
            params=model,
            result=MemoriesResult,
            handler=h + name,
        )

    return (
        read(
            RECALL_OP,
            "Recall what is remembered of me that fits a request",
            "what do you remember about my travel habits",
            RecallParams,
            "recall",
        ),
        read(
            "memories.list",
            "List everything that is remembered of me, with its author and time",
            "show all that you remember of me",
            ListParams,
            "list",
        ),
        write(
            "memories.keep",
            "Remember a fact or a preference that I state",
            "remember that I prefer short answers",
            KeepParams,
            "keep",
        ),
        write(
            "memories.correct",
            "Correct one memory of me; its earlier text is deleted",
            "correct what you remember of my working hours",
            CorrectParams,
            "correct",
        ),
        write(
            "memories.delete",
            f"Delete one memory of me. {DELETED}",
            "forget that I like tea",
            DeleteParams,
            "delete",
            effect=Effect.DESTRUCTIVE,
            own_thing=OwnThing.CONFIRMED,
        ),
        write(
            "memories.switch",
            "Switch the memory of my runs on or off",
            "stop remembering things about me",
            SwitchParams,
            "switch",
            scope="kv:write",
        ),
        write(
            RECORD_OP,
            "Keep the short result of the present run",
            "arbora keeps what the run found",
            RecordParams,
            "record",
            principals=PrincipalRule.PROCESS_ONLY,
            free_in_run=FreeInRun.ALWAYS,
        ),
    )


specs = operations
