"""What takes stored data away waits for a person (ARBORA-OPS-R867.13)."""

from __future__ import annotations

import enum
import functools
import json
import re
import typing
from collections.abc import Iterator
from typing import Any

import medulla.generated.models as models
import msgpack
import pytest
from pydantic import BaseModel

from arbora.api.invoke.action_class import action_class
from arbora.api.invoke.approval_rules import default_rules
from arbora.api.invoke.hidden_removals import may_remove, milder_way
from arbora.api.invoke.local_effect import local_effective_op
from arbora.api.invoke.personal_acts import CARRIERS, content_refusal
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Confirm, Effect, OpSpec, Registry
from arbora.api.registry.engine_changes import (
    ENGINE_CHANGES,
    is_removal,
    judged_removal,
)
from arbora.api.registry.offer import NOT_SERVED_METHODS

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.13")

#: The words that name a removal. The table decides; the words only find a wrong entry.
_REMOVING = re.compile(
    r"clear|delet|drop|erase|evict|prune|purge|remove|replace|retire|revoke|tombstone"
    r"|truncate|unbind|unref|withdraw",
    re.IGNORECASE,
)


@functools.cache
def _registry() -> Registry:
    return get_registry()


@functools.cache
def _ruled() -> frozenset[str]:
    """The action classes that get an approval rule at the first start."""
    rules = default_rules("t", _registry())
    return frozenset(rule["approvalActionKind"] for _, rule in rules)


@functools.cache
def _writes() -> dict[str, OpSpec]:
    """Every offered operation of the engine that changes something, by its method."""
    offered = (op for op in _registry() if op.id.startswith("eg."))
    return {
        op.id.rpartition(".")[2]: op for op in offered if op.effect is not Effect.READ
    }


def test_the_table_holds_every_changing_method_of_the_contract() -> None:
    assert _writes().keys() == ENGINE_CHANGES.keys()
    assert "Reconcile" in NOT_SERVED_METHODS
    assert is_removal("AMethodOfALaterEngine")


def test_what_replaces_a_whole_node_names_the_way_that_does_not() -> None:
    assert is_removal("AddNode") and is_removal("TxnAddNode")
    assert not is_removal("CreateNodeIfAbsent")
    said = milder_way("eg.graph.AddNode")["instead"]
    assert {"CreateNodeIfAbsent", "CompareAndSetNodeFields"} <= set(
        re.findall(r"\w+", said)
    )
    assert "upsert_node" in milder_way("eg.graph.BatchUpdate")["instead"]
    assert milder_way("eg.graph.RemoveNode") == milder_way("fleet.call") == {}


def test_every_entry_says_why() -> None:
    assert [name for name, entry in ENGINE_CHANGES.items() if not entry.reason] == []


def test_a_removal_needs_a_plan_and_has_an_approver_from_the_first_start() -> None:
    removals = [op for name, op in _writes().items() if is_removal(name)]
    asked = {(op.effect, op.confirm) for op in removals}
    assert asked == {(Effect.DESTRUCTIVE, Confirm.PLAN)}
    assert {op.id for op in removals} <= _ruled()


def test_a_removal_that_could_only_time_out_is_not_offered() -> None:
    offered = {op.id for op in _registry()}
    assert "eg.transactions.TxnAddEdge" in offered
    assert not offered & {
        "eg.transactions.TxnAddNode",
        "eg.transactions.TxnRemoveNode",
        "eg.transactions.TxnRemoveEdge",
    }


#: The methods with a removing name that are no removal, each with the reason.
NAMED_LIKE_ONE = {
    "UnbindQueue": "a service binds the queue again",
    "SupersedeEdge": "the earlier edge stays readable",
}


def test_a_method_with_a_removing_name_is_a_removal() -> None:
    named = {name for name in _writes() if _REMOVING.search(name)}
    assert named - NAMED_LIKE_ONE.keys() <= {n for n in named if is_removal(n)}


def _parts(annotation: Any) -> Iterator[Any]:
    yield annotation
    for part in typing.get_args(annotation):
        yield from _parts(part)


def _values(annotation: Any) -> Iterator[str]:
    """The names that a field may hold."""
    for part in _parts(annotation):
        if typing.get_origin(part) is typing.Literal:
            yield from map(str, typing.get_args(part))
        elif isinstance(part, type) and issubclass(part, enum.Enum):
            yield from (str(member.value) for member in part)


def _models(annotation: Any) -> Iterator[type[BaseModel]]:
    for part in _parts(annotation):
        if isinstance(part, type) and issubclass(part, BaseModel):
            part.model_rebuild()  # else a field can hide behind an unresolved name
            yield part


def _request(method: str) -> type[BaseModel] | None:
    model = getattr(models, f"Method{method}Params", None)
    if model is not None:
        model.model_rebuild()
    return model


def _places(model: type[BaseModel], before: str, above: frozenset[Any]) -> Any:
    """Every ``path`` and ``path=value`` in a request, to the depth of five models."""
    if model in above or len(above) > 5:
        return
    for name, field in model.model_fields.items():
        path = before + (field.alias or name)
        yield path
        yield from (f"{path}={value}" for value in _values(field.annotation))
        for part in _models(field.annotation):
            yield from _places(part, f"{path}.", above | {model})


def _actions(method: str) -> set[tuple[str, str]]:
    """The inner actions of a method: the field that names one, and its name."""
    request = _request(method)
    field = getattr(request, "model_fields", {}).get("op")
    return {
        (tag, value)
        for part in _models(getattr(field, "annotation", None))
        for tag in {"op", "operation"} & part.model_fields.keys()
        for value in _values(part.model_fields[tag].annotation)
    }


#: The inner actions that take data or a right away.
REMOVING_ACTIONS = {
    "AgentComponent": {"retire"},
    "AgentGraph": {"retire"},
    "AgentLibrary": {"retire"},
    "AgentTemplate": {"retire"},
    "ConnectorPack": {"unbind", "retire", "revoke_conformance_evidence"},
    "DashboardAsset": {"revoke", "delete"},
    "DecisionLog": {"compact"},
    "EdgeIndex": {"drop"},
    "GovernedChange": {"revoke"},
    "RbacElevation": {"revoke"},
    "SemanticIndex": {
        "admit_source_reconcile",
        "admit_source_replacement",
        "drop_binding",
    },
    "SourceConnectionControl": {"delete"},
    "Stewardship": {"revoke"},
}


def _removing(method: str) -> set[str]:
    actions = _actions(method)
    return {
        name for tag, name in actions if judged_removal(method, {"op": {tag: name}})
    }


def test_every_inner_action_of_the_contract_is_judged() -> None:
    with_actions = [method for method in ENGINE_CHANGES if _actions(method)]
    found = {method: _removing(method) for method in with_actions}
    assert len(found) > 30
    assert {method: names for method, names in found.items() if names} == (
        REMOVING_ACTIONS
    )
    assert [method for method in found if not may_remove(_writes()[method].id)] == []


#: Every place in a request whose name or value reads like a removal, and what judges it.
READ_LIKE_ONE = {
    "AccessRequestOpen": "the state of a request record; granting is another method",
    "AddTriples": "replace_named is judged",
    "AgentGraph": "kind reads how a retirement ended; retire itself is judged",
    "AgentTemplate": "kind reads how a retirement ended; retire itself is judged",
    "Claims": "a retired claim keeps its evidence and its history",
    "MeetingTranscriptRevision": "a new version; the earlier transcript stays",
    "DeclareEmbeddingSpace": "replace_vectors is judged",
    "MemoryRemember": "an earlier memory names its successor and stays",
    "MineAnomaly": "clearance_labels bounds what is read",
    "MineClassifyPredict": "clearance_labels bounds what is read",
    "MineCluster": "clearance_labels bounds what is read",
    "MineReduce": "clearance_labels bounds what is read",
    "PublishCurrentPlan": "truncated tells that a context was cut",
    "SubmitChangeset": "the source history keeps the earlier text",
    "TxnPlanWriteback": "clearance_labels bounds what is read",
    "AgentComponent": "status reads how a retirement ended; the rest is a record",
    "AgentLibrary": "lifecycle filters a list",
    "ConnectorPack": "allow_mass_withdrawal is judged",
    "DecisionCommit": "a record of what was weighed",
    "DecisionLog": "a changed policy or a revoked rule stays in the record",
    "DeliveryReport": "the state of a delivery",
    "FleetCatalog": "a cleared override can be set again",
    "Glossary": "a term names its successor and stays",
    "IndexRepository": "tombstones and deleted branches are judged",
    "KnowledgeCuration": "a proposal that a person decides",
    "Maintain": "delete is judged",
    "PolicyEvolution": "the end of a completion",
    "ProposalPut": "a proposal that a person decides",
    "ProposalRevise": "an edit of a proposal",
    "SemanticIndex": "the next state dropping is judged",
    "SourceIngest": "withdrawals are judged",
    "SubmitSymbolEdit": "the source history keeps the earlier text",
    "WorkflowRegistry": "a withdrawn workflow is judged",
}


def _suspicious(method: str) -> set[str]:
    request = _request(method)
    places = _places(request, "", frozenset()) if request is not None else ()
    known = {
        f"op.{tag}={name}"
        for tag, name in _actions(method)
        if name in REMOVING_ACTIONS.get(method, ())
    }
    return {place for place in places if _REMOVING.search(place)} - known


def test_every_argument_that_reads_like_a_removal_was_looked_at() -> None:
    open_methods = {
        method
        for method, entry in ENGINE_CHANGES.items()
        if not entry.removes and _writes()[method].id not in CARRIERS
    }
    found = {method for method in open_methods if _suspicious(method)}
    assert found == READ_LIKE_ONE.keys()


def _batch(*operations: dict[str, Any]) -> dict[str, Any]:
    return {"operations_msgpack": msgpack.packb(list(operations))}


def _graphs(*batches: Any) -> dict[str, Any]:
    return {"batches_msgpack": list(msgpack.packb([["g", held] for held in batches]))}


def _update(text: str) -> dict[str, Any]:
    return {"event_type": "sparql_http_update_v1", "query": text}


def _graph_write(**event: str) -> dict[str, Any]:
    return {"event_type": "rdf_graph_write", "query": json.dumps(event)}


ADD = {"op": "upsert_node", "id": "a", "properties": {"op": "remove_node"}}
GONE = {"op": "remove_node", "id": "a"}
JOINED = {"op": "upsert_edge", "source": "a", "target": "b", "properties": {}}
#: Texts that remove: the keyword itself, and what hides it or can not be read.
REMOVING_UPDATES = [
    "DELETE DATA { <a:s> <a:p> <a:o> }",
    "INSERT DATA { <a:s> <a:p> 'x' } ; clear all",
    "PREFIX d: <a:b#>\nDROP GRAPH <a:g>",
    "INSERT DATA { <a:s> <a:p> '''it's''' }; MOVE <a:g> TO <a:h>",
    "COPY <a:g> TO <a:h>",
    "INSERT DATA { <a:s> <a:p> 'open }",
    r"INSERT DATA {}; \u0044ELETE WHERE { ?s ?p ?o }",
    "SELECT * { ?s ?p ?o }",
    "",
    *(
        f"INSERT DATA{{<a:a><a:b><a:c>}}{more}"
        for more in (
            ";CLEARALL",
            ";DROPALL",
            ";DELETEWHERE{?s?p?o}",
            ";DELETEDATA{<a:a><a:b><a:c>}",
            ";MOVE<a:a>TO<a:b>",
            ";MOVE:a TO:b",
            ";DROPGRAPH:g",
            ";INSERT DATA{<a:a><a:b><a:c>}",
            ";",
        )
    ),
    "INSERT { ?s <a:p> 1 } WHERE { ?s <a:p> ?o }",
    "LOAD <a:x> INTO GRAPH <a:g>",
    r'INSERT DATA { <a:s> <a:p> "\u0022 };CLEARALL#" }',
    "INSERT DATA { <a:s> <a:p> '' } # \r;CLEARALL",
]
REMOVING_CALLS: list[tuple[str, dict[str, Any]]] = [
    ("EdgeIndex", {"op": {"op": "drop"}}),
    ("EdgeIndex", {"op": "drop"}),
    ("EdgeIndex", {"op": {"op": "create", "operation": "drop"}}),
    ("AgentLibrary", {"op": {"operation": "retire"}}),
    ("ConnectorPack", {"op": {"op": "unbind"}}),
    (
        "ConnectorPack",
        {"op": {"op": "import", "request": {"allow_mass_withdrawal": True}}},
    ),
    ("DashboardAsset", {"op": {"op": "delete"}}),
    ("SemanticIndex", {"op": {"op": "transition_binding", "next_state": "dropping"}}),
    ("WorkflowRegistry", {"op": {"registration": {"lifecycle": "withdrawn"}}}),
    ("Maintain", {"delete": True}),
    ("Maintain", {}),
    ("RdfStageCommit", {"mode": "replace"}),
    ("AddTriples", {"replace_named": True}),
    ("SourceIngest", {"full": True}),
    ("SourceIngest", {"full": False, "request": {"withdrawals": [{"entity": "a"}]}}),
    ("IndexRepository", {"scope": {"tombstones": [{}]}}),
    ("IndexRepository", {"scope": {"refs": [{"status": "deleted"}]}}),
    ("BatchUpdate", _batch(ADD, GONE)),
    ("BatchUpdate", _batch(JOINED)),
    ("BatchUpdate", _batch({"op": "add_node", "id": "a", "properties": {}})),
    ("StartSourceDrain", {"connector": "c", "stream": "s", "mode": "full"}),
    ("StartSourceDrain", {"connector": "c", "stream": "s", "mode": "reconcile"}),
    ("StartSourceDrain", {}),
    ("BatchUpdate", _batch({"op": "an_operation_of_a_later_engine"})),
    ("BatchUpdate", {"operations_msgpack": [193]}),
    ("MultiGraphBatchUpdate", _graphs(msgpack.packb([ADD]), msgpack.packb([GONE]))),
    ("MultiGraphBatchUpdate", _graphs([ADD, GONE])),
    ("ApplyMutation", _graph_write(mode="replace")),
    ("ApplyMutation", _graph_write(body="")),
    *(("ApplyMutation", _update(text)) for text in REMOVING_UPDATES),
]


@pytest.mark.parametrize(("method", "params"), REMOVING_CALLS)
def test_a_removal_inside_another_method_asks_like_a_named_one(
    method: str, params: dict[str, Any]
) -> None:
    op = _writes()[method]
    judged = local_effective_op(op, params)
    assert (judged.effect, judged.confirm) == (Effect.DESTRUCTIVE, Confirm.PLAN)
    kind = action_class(op.id, params)
    assert kind == f"{op.id}:removal"
    assert kind in _ruled() and op.id not in _ruled()


ADDING_UPDATES = [
    "INSERT DATA { <a:DELETE> <a:p> 'DELETE; DROP ALL' }",
    "# DELETE\nPREFIX d: <a:drop#>\nBASE <a:x> insert data{d:clear a d:drop}# end",
    "INSERT DATA { GRAPH <a:g> { <a:s> <a:p> \"a\\\"}\", 1.5 } . _:b <a:p> '''it's }'''@en }",
]


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("EdgeIndex", {"op": {"op": "create"}}),
        ("Maintain", {"delete": False}),
        ("AddTriples", {"turtle": "", "replace_named": None}),
        ("RdfStageCommit", {"mode": "merge"}),
        ("StartSourceDrain", {"connector": "c", "stream": "s", "mode": "delta"}),
        ("SourceIngest", {"request": {"withdrawals": []}}),
        ("IndexRepository", {"scope": {"refs": [{"status": "live"}]}}),
        ("BatchUpdate", _batch(ADD)),
        ("MultiGraphBatchUpdate", _graphs(msgpack.packb([ADD]))),
        ("ApplyMutation", _graph_write(mode="merge")),
        *(("ApplyMutation", _update(text)) for text in ADDING_UPDATES),
    ],
)
def test_the_same_method_without_a_removal_runs_as_before(
    method: str, params: dict[str, Any]
) -> None:
    op = _writes()[method]
    assert local_effective_op(op, params).effect is Effect.WRITE
    assert action_class(op.id, params) == op.id


def _carried(carrier: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
    """The arguments with which ``carrier`` carries one method."""
    inside = {"method": method, "params": params}
    field = CARRIERS[carrier]
    if field == "mutation":
        return {field: inside}
    envelope = {"mutation": {"operations": [{"method": inside}]}}
    return {field: [envelope] if field.endswith("s") else envelope}


NAMED = [("RemoveNode", {"node_id": "a"}), ("KvDelete", {"key": "a"})]
#: One carrier in another one, which is refused whatever it holds.
NESTED = [
    (carrier.rpartition(".")[2], _carried(carrier, "AddEdge", {}))
    for carrier in CARRIERS
]


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize(
    ("method", "params"), [*NAMED, *REMOVING_CALLS, *NESTED, ("Reconcile", {})]
)
def test_no_carrier_holds_a_removal(
    carrier: str, method: str, params: dict[str, Any]
) -> None:
    given = _carried(carrier, method, params)
    refused = content_refusal(carrier, given, _registry())
    assert refused is not None and refused.code == "POLICY_DENIED"
    assert refused.details == {"reason": "direct_call_required", "method": method}


@pytest.mark.parametrize("carrier", CARRIERS)
def test_a_carrier_holds_an_ordinary_write(carrier: str) -> None:
    given = _carried(carrier, "BatchUpdate", _batch(ADD))
    assert content_refusal(carrier, given, _registry()) is None


@pytest.mark.parametrize(
    ("text", "instead"),
    [
        ('mutation { deleteNode(id: "a") { id } }', "eg.graph.RemoveNode"),
        ("query A { a } # x\nmutation B { addEdge(x: 1) { id } }", "eg.graph.AddEdge"),
        ("subscription { a }", "an operation of eg.graph"),
        ('{ a(x: "open) }', "an operation of eg.graph"),
        ("} mutation { a }", "an operation of eg.graph"),
        ('# \r{\nmutation { deleteNode(id: "a") { id } }', "eg.graph.RemoveNode"),
        ('query A { a(x: """ " ) } mutation { b } #""") }', "an operation of eg.graph"),
        ("{ a } mutation{ b }", "an operation of eg.graph"),
        ("query A ( ] { a }", "an operation of eg.graph"),
        ("", "an operation of eg.graph"),
    ],
)
def test_graphql_only_reads(text: str, instead: str) -> None:
    refused = content_refusal("eg.query.GraphQl", {"query": text}, _registry())
    assert refused is not None and refused.code == "POLICY_DENIED"
    assert refused.details["next_step"] == f"call {instead}"


@pytest.mark.parametrize(
    "text",
    [
        '{ mutation(x: "mutation {") { id } }',
        "query mutations { deleteNode { id } }",
        "query A($n: Int = 1) @live(if: true) { a(first: $n) { ...f } }"
        " fragment f on mutation { id }",
    ],
)
def test_a_graphql_read_runs(text: str) -> None:
    given = {"query": text}
    assert content_refusal("eg.query.GraphQl", given, _registry()) is None
