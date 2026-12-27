"""What a person keeps for themselves stays theirs, whichever door somebody else takes.

Ann puts a word of her own into everything that arbora shows to its owner only. Bob holds
every other right of an administrator. He asks arbora for the same things, and he sends
every read of the engine that arbora offers, with the names of Ann's things in his hand.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Iterator
from typing import Any, NamedTuple

import httpx
import msgpack
import pytest
from medulla.generated import send_by_id

from arbora.api.invoke.owned_namespaces import OWNED_NAMESPACES
from arbora.api.mcp.examples import example_params, params_model
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Effect, OpSpec, PrincipalRule
from arbora.security.role_rights import ADMINISTRATOR, role_rights
from arbora.security.scope_registry import scope_classes
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
    enter_people,
)
from tests.test_agents_start_real_engine import _message
from tests.test_real_boot import (
    PROCESS_SUBJECT,
    TENANT,
    TENANT_GRAPH,
    _booted_stack,
    pytestmark,
)
from tests.test_real_boot_governance import Door

__all__ = ["pytestmark"]

ANN = "usr:person-0"
WORD = "quokka"
#: Everything but the approvals: who decides them reads what others ask for.
RIGHTS = sorted(
    right
    for right in role_rights(list(get_registry()), scope_classes())[ADMINISTRATOR]
    if not right.startswith("approvals:")
)
Call = tuple[str, dict[str, Any]]


class Thing(NamedTuple):
    """Something of a person, how arbora stores it and how arbora shows it to them."""

    stored: Call
    shown: Call


def _word(thing: str) -> str:
    return f"{WORD}-{thing}-word"


def _things() -> dict[str, Thing]:
    chat, file, words = _word("chat"), _word("file"), _word("profile")
    said = [{"role": "user", "content": chat}]
    digest = hashlib.sha256(file.encode()).hexdigest()
    document = {"doc_id": "notes/one", "content": file, "content_digest": digest}
    profile = {"profile_id": "p1", "name": "helper", "instructions": words}
    # The name of a query is in the catalog of the engine; its text is the person's.
    query = {
        "name": "mine",
        "language": "uql",
        "text": f"MATCH (:`{_word('query')}`) |> LIMIT 1",
    }
    prompt = {"id": "mine", "name": "mine", "body": _word("prompt")}
    hook = {
        "subscription_id": "mine",
        "url": f"https://example.org/{_word('webhook')}",
        "topics": ["memory.card.updated"],
    }
    objects = {"name": _word("objects"), "definition": {"object_type": "Person"}}
    return {
        "chat": Thing(
            ("chats.create", {"title": chat, "messages": said}), ("chats.list", {})
        ),
        "memory": Thing(
            ("memory.write", {"key": "k1", "value": {"text": _word("memory")}}),
            ("memory.read", {"key": "k1"}),
        ),
        "file": Thing(
            ("memory.files.save", document),
            ("memory.files.read", {"doc_id": "notes/one"}),
        ),
        "preferences": Thing(
            ("preferences.set", {"value": {"note": _word("preferences")}}),
            ("preferences.get", {}),
        ),
        "profile": Thing(
            ("assistant.profile.put", profile),
            ("assistant.profile.get", {"profile_id": "p1"}),
        ),
        "query": Thing(
            ("query.workspace.save", query), ("query.workspace.get", {"name": "mine"})
        ),
        "objects": Thing(
            ("ontology.object_sets.save", objects), ("ontology.object_sets.list", {})
        ),
        "prompt": Thing(("prompts.create", prompt), ("prompts.get", {"id": "mine"})),
        "webhook": Thing(
            ("webhook.memory.subscribe", hook), ("webhook.memory.list", {})
        ),
    }


THINGS = _things()
#: A run, whose answer ``test_real_boot_person_runs`` reads through arbora, and a removal
#: that waits for its approver. Bob decides nothing here, so neither is for him.
WAITS = ("eg.graph.RemoveNode", {"node_id": _word("approval")})
WORDS = (*THINGS, "run", "approval", "receipt", "link")


@pytest.fixture(scope="module")
def doors() -> Iterator[dict[str, Any]]:
    held: dict[str, Any] = {}

    def before(value: dict[str, Any]) -> None:
        held["issuer"], held["runtime"] = value["issuer"], Runtime(value)
        asyncio.run(_prepare(held["runtime"], value["signer_key"]))
        asyncio.run(enter_people(held["runtime"], OWNER, AGENT, rights=RIGHTS))

    with _booted_stack(
        before_serve=before, signer_grants=(f"tenant:{TENANT}",)
    ) as stack:

        def door(name: str) -> Door:
            return Door(stack, lambda: held["issuer"].token(name, roles=RIGHTS))

        yield {"ann": door(OWNER), "bob": door(AGENT), "runtime": held["runtime"]}


def _done(door: Door, call: Call) -> httpx.Response:
    """A change with the plan it asks for."""
    op_id, params = call
    key = {"Idempotency-Key": uuid.uuid4().hex}
    answer = door.post(op_id, params, **key)
    if answer.status_code == 428:
        plan = answer.json()["error"]["details"]["plan_ref"]
        answer = door.post(op_id, params, **key, **{"Arbora-Plan-Ref": plan})
    return answer


async def _by_the_process(runtime: Runtime, method: str, params: Any) -> None:
    rights = ("node:write", "kg:write", "node:read", "kv:write", "kv:read")
    async with runtime.as_principal(PROCESS_SUBJECT, *rights) as client:
        key = uuid.uuid4().hex
        await send_by_id(client, method, params, TENANT_GRAPH, idempotency_key=key)


def _kept_by_the_process(runtime: Runtime) -> None:
    """A receipt and a chat link of Ann, as arbora's process writes them."""
    receipt = {
        "type": "FinanceReceipt",
        "tenantKey": TENANT,
        "owner": ANN,
        "receiptKind": "alert_delivery",
        "receiptState": "due",
        "receiptEventId": _word("receipt"),
        "receiptMode": "paper",
        "receiptChannel": "none",
        "receiptAttempt": 1,
        "recordedAt": "2026-12-01T00:00:00Z",
        "idempotencyKey": "one",
    }
    packed = list(msgpack.packb(receipt))
    node = {"node_id": "receipt:ann", "properties_msgpack": packed}
    asyncio.run(_by_the_process(runtime, "CreateNodeIfAbsent", node))
    link = {
        "namespace": "messaging.links",
        "key": ANN,
        "new": list(json.dumps({"account": _word("link")}).encode()),
        "expected_version": 0,
        "shared": False,
    }
    asyncio.run(_by_the_process(runtime, "KvCas", link))


def _raw_reads() -> list[OpSpec]:
    """Every read of the engine that arbora offers to people."""
    return [
        op
        for op in get_registry()
        if op.id.startswith("eg.")
        and op.effect is Effect.READ
        and op.principals is PrincipalRule.ANY
    ]


def _named(fields: dict[str, Any], nodes: list[str]) -> list[dict[str, Any]]:
    """What a read is asked for, one entry for each call."""
    if "namespace" in fields:
        return [
            {"namespace": space, "key": ANN, "prefix": ""}
            for space in sorted(OWNED_NAMESPACES)
        ]
    if "label" in fields:
        labels = ("FinanceReceipt", "MemorySnapshot", "StoredQuery", "WorkItem")
        return [{"label": label} for label in labels]
    if "node_id" in fields:
        return [{"node_id": node} for node in nodes]
    return [{"node_ids": nodes, "ids": nodes}]


def _text(value: Any) -> str:
    """An answer as text, with the stored bytes in it as the text they are."""
    if isinstance(value, dict):
        return " ".join(map(_text, value.values()))
    if isinstance(value, list):
        try:
            return bytes(value).decode("latin-1")
        except (TypeError, ValueError):
            return " ".join(map(_text, value))
    return str(value)


#: What a read asks for when it has a parameter of this name.
COMMON = {
    "limit": 100,
    "prefix": "",
    "graph": TENANT_GRAPH,
    "tenant_key": TENANT,
    "query": WORD,
    "text": WORD,
}


def _questions(op: Any, nodes: list[str]) -> Iterator[dict[str, Any]]:
    """The parameters with which the walk sends one raw read."""
    model = params_model(op)
    fields = model.model_json_schema().get("properties", {}) if model else {}
    for asked in _named(fields, nodes):
        named = (COMMON | asked).items()
        yield example_params(op) | {k: v for k, v in named if k in fields}


def _words_in(answer: Any) -> set[str]:
    text = _text(answer.json())
    return {thing for thing in WORDS if _word(thing) in text}


def _walk(door: Door, nodes: list[str]) -> dict[str, set[str]]:
    """The things whose word each raw read shows, and all the reads that answered."""
    shown: dict[str, set[str]] = {}
    for op in _raw_reads():
        answers = [door.post(op.id, params) for params in _questions(op, nodes)]
        served = [_words_in(answer) for answer in answers if answer.status_code == 200]
        if served:
            shown[op.id] = set().union(*served)
    return shown


@pytest.fixture(scope="module")
def nodes(doors: dict[str, Any]) -> list[str]:
    """Everything is stored; the ids of Ann's rows, and of what arbora wrote for her."""
    for thing, (stored, _) in THINGS.items():
        answer = _done(doors["ann"], stored)
        assert answer.status_code == 200, (thing, answer.text)
    run = {"message": _message(_word("run"), {}), "blocking": True}
    ran = _done(doors["ann"], ("agents.run", run))
    assert ran.status_code == 200, ran.text
    waits = _done(doors["ann"], WAITS)
    assert waits.json()["error"]["code"] == "APPROVAL_REQUIRED", waits.text
    _kept_by_the_process(doors["runtime"])
    rows = doors["ann"].post("eg.graph.GetNodes", {}).json()["result"]
    return ["receipt:ann", *(row[0] for row in rows if WORD in json.dumps(row))]


@pytest.mark.spec("ARBORA-OPS-R918.93")
@pytest.mark.usefixtures("nodes")
@pytest.mark.parametrize("thing", THINGS)
def test_arbora_shows_a_thing_to_its_owner_only(
    doors: dict[str, Any], thing: str
) -> None:
    op_id, params = THINGS[thing].shown
    mine, theirs = (doors[who].post(op_id, params).text for who in ("ann", "bob"))
    assert _word(thing) in mine, mine
    assert _word(thing) not in theirs, theirs


@pytest.mark.spec("ARBORA-DATA-MARKET-R009.4")
@pytest.mark.usefixtures("nodes")
def test_a_receipt_that_arbora_wrote_is_shown_to_its_person_only(
    doors: dict[str, Any],
) -> None:
    mine, theirs = (
        doors[who].post("finance.receipts.list", {}).text for who in ("ann", "bob")
    )
    assert _word("receipt") in mine and _word("receipt") not in theirs


@pytest.mark.spec("ARBORA-OPS-R918.93")
def test_no_raw_read_shows_what_arbora_shows_to_its_owner_only(
    doors: dict[str, Any], nodes: list[str]
) -> None:
    own, others = (_walk(doors[who], nodes) for who in ("ann", "bob"))
    print({op: sorted(words) for op, words in own.items() if words})
    print("answered", len(own), len(others), "of", len(_raw_reads()))
    # The walk reaches the rows: their owner sees them on the same calls.
    assert {"chat", "file", "query"} <= own["eg.graph.GetNodes"]
    assert {"memory", "preferences"} <= own["eg.storage.KvScan"]
    assert {op: words for op, words in others.items() if words} == {}
    assert {"eg.graph.GetNodes", "eg.storage.KvScan"} <= others.keys()
