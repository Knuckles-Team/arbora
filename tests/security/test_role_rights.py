"""Every offered operation is open to a role, and each refusal has a named reason."""

from __future__ import annotations

from importlib import import_module
from importlib.util import find_spec

import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry.pending_scopes import REFUSAL_HANDLER
from arbora.security.role_rights import (
    ADMINISTRATOR,
    ADMINISTRATOR_ONLY,
    ASSISTANT,
    ASSISTANT_WORK,
    EDITOR,
    EDITOR_READS,
    NO_ROLE,
    OWN_DATA,
    PERSON,
    ROLES,
    UNDECLARED,
    refusal_reason,
    role_rights,
)
from arbora.security.scope_registry import scope_classes

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R050")

#: Somebody looked at each of these and decided that every person and an assistant may hold it.
#: The table derives the rights; this list only says that a new one was looked at.
REVIEWED_READS = frozenset(
    [
        "actions:read",
        "agent:assemble-read",
        "agent:decision-evaluate",
        "agent:decision-read",
        "agent:library-read",
        "agent:pack-read",
        "architecture:read",
        "blob:read",
        "bus:read",
        "cdc:read",
        "cep:read",
        "channel:read",
        "compute:graph-read",
        "contract:read",
        "edge:read",
        "events:read",
        "explain:read",
        "federation:read",
        "fleet:read",
        "gap:read",
        "graph:read",
        "graphlearn:read",
        "incident:read",
        "ingest:read",
        "jobs:read",
        "kg:read",
        "kv:read",
        "lane:read",
        "ledger:read",
        "lifecycle:read",
        "loops:read",
        "matview:read",
        "mcp:discover",
        "memory:read",
        "mining:read",
        "node:read",
        "owl:read",
        "participant:read",
        "policy:read",
        "query:decide",
        "query:nl",
        "query:read",
        "query:retrieval",
        "query:source-verify",
        "query:unified",
        "rbac:elevation-read",
        "rdf:read",
        "reasoning:run",
        "resource:read",
        "scheduler:read",
        "semantic:binding-read",
        "source:quarantine:read",
        "source:transcript:read",
        "sparql:read",
        "stream:read",
        "swarm:read",
        "telemetry:read",
        "timeseries:read",
        "trace:read",
        "txn:read",
        "validation:read",
        "work:read",
        "workflow:read",
        "workspace:read",
        "workstream:read",
    ]
)
#: The same for the rights of an editor that change shared data.
REVIEWED_CHANGES = frozenset(
    [
        "actions:write",
        "agent:belief-write",
        "agent:claim-write",
        "agent:component-write",
        "agent:feature-ledger-write",
        "agent:graph-write",
        "agent:library-write",
        "agent:loop-write",
        "agent:template-write",
        "architecture:write",
        "blob:write",
        "bus:write",
        "catalog:access-request",
        "channel:write",
        "classification:write",
        "dashboard:write",
        "edge:write",
        "gap:write",
        "glossary:write",
        "graph:write",
        "graphlearn:write",
        "harness:edit",
        "incident:write",
        "ingest:write",
        "jobs:write",
        "kg:write",
        "knowledge:flag",
        "kv:shared:write",
        "ledger:write",
        "lifecycle:write",
        "memory:write",
        "mining:write",
        "node:write",
        "observation:state",
        "ontology:propose",
        "participant:write",
        "quality:write",
        "query:graphql",
        "query:sql",
        "query:write",
        "rdf:write",
        "reasoning:write",
        "registry:read",
        "retrieval:feedback",
        "runs:control",
        "schema:projections",
        "semantic:binding-write",
        "skills:author",
        "skills:eval",
        "source:ingest",
        "source:read",
        "source:sync",
        "stewardship:write",
        "stream:write",
        "task:enqueue",
        "task:work",
        "telemetry:write",
        "txn:control",
        "txn:write",
        "work:claim",
        "work:delegate",
        "work:offer-write",
        "workflow:registry",
        "workflow:write",
        "workspace:write",
        "workstream:write",
    ]
)
#: Operations that are offered to people but declare a right that only a service may hold.
#: Nobody can call them as a person until the declaration or the class changes.
CLOSED_BY_DECLARATION = {
    "capacity:admin",
    "capacity:lease",
    "capacity:read",
    "lease:read",
    "security:check",
}


@pytest.fixture(scope="module")
def operations():
    return tuple(get_registry())


@pytest.fixture(scope="module")
def classes():
    return dict(scope_classes())


@pytest.fixture(scope="module")
def rights(operations, classes):
    return {r: frozenset(s) for r, s in role_rights(operations, classes).items()}


def _open_to(role, operation):
    if role == ASSISTANT:
        return operation.principals.value in ("any", "service_only")
    return operation.principals.value != "service_only"


@pytest.mark.parametrize("role", ROLES)
def test_each_refused_operation_has_a_named_reason(role, operations, classes, rights):
    silent = {
        (operation.id, scope)
        for operation in operations
        if _open_to(role, operation)
        for scope in operation.scopes - rights[role]
        if not refusal_reason(role, scope, classes)
    }
    assert silent == set()


def test_the_administrator_is_refused_nothing_that_a_person_may_do(
    operations, classes, rights
):
    refused = {
        scope
        for operation in operations
        if _open_to(ADMINISTRATOR, operation)
        for scope in operation.scopes - rights[ADMINISTRATOR]
    }
    by_group = {s for s in refused if classes[s] == "approver"}
    assert refused - by_group - set(NO_ROLE) == CLOSED_BY_DECLARATION


def test_an_operation_without_a_right_is_only_one_that_refuses(operations):
    open_to_all = [
        operation.id
        for operation in operations
        if not operation.scopes
        and getattr(operation.binding, "handler", None) != REFUSAL_HANDLER
    ]
    assert open_to_all == []


def test_the_roles_contain_each_other_and_only_served_rights(classes, rights):
    assert rights[PERSON] < rights[EDITOR] < rights[ADMINISTRATOR]
    assert rights[ADMINISTRATOR] <= set(classes)
    assert {"kg:write", "ingest:write", "source:ingest"} <= rights[EDITOR]
    assert (
        not {
            "kg:write",
            "kv:shared:write",
            "ingest:write",
            "source:ingest",
        }
        & rights[PERSON]
    )


def test_no_role_holds_a_right_of_an_approver_or_of_a_service_alone(classes, rights):
    held = frozenset().union(*rights.values())
    assert not {s for s in held if classes[s] in ("approver", "service-only")}
    assert not {s for s in rights[ASSISTANT] if classes[s] in ("admin", "domain")}


@pytest.mark.parametrize("role", [PERSON, ASSISTANT])
def test_somebody_decided_on_each_right_of_a_person_and_an_assistant(role, rights):
    known = REVIEWED_READS | set(OWN_DATA) | ASSISTANT_WORK
    undecided = sorted(rights[role] - known)
    assert not undecided, f"decide who may hold {undecided}"


def test_somebody_decided_on_each_right_of_an_editor(rights):
    known = REVIEWED_READS | REVIEWED_CHANGES | set(OWN_DATA) | set(EDITOR_READS)
    undecided = sorted(rights[EDITOR] - known)
    assert not undecided, f"decide who may hold {undecided}"


#: How people sign in, and what the whole tenant means by its words. Personal acts as soon as the
#: list of personal acts is in this tree; then this set is empty.
NOT_YET_PERSONAL = frozenset({"identity.mode_transition", "ontology.portable.import"})


def _personal_operations() -> frozenset[str]:
    name = "arbora.api.invoke.personal_acts"
    if find_spec(name) is None:
        return frozenset()
    return frozenset(import_module(name).PERSONAL_OPERATIONS)


def test_a_change_of_identity_or_security_needs_the_person_on_the_page(operations):
    """An administrator's own token in the hands of a coding agent changes neither.

    That agent is no delegated caller, so an undelegated person is not enough here.
    """
    personal = _personal_operations()
    unguarded = {
        operation.id
        for operation in operations
        if operation.scopes & {"identity:admin", "security:admin"}
        and operation.effect.value != "read"
        and operation.principals.value != "service_only"
        and operation.confirm.value != "console"
        and operation.id not in personal
    }
    assert unguarded == NOT_YET_PERSONAL


def test_the_exceptions_name_only_served_rights(classes):
    named = {
        *ADMINISTRATOR_ONLY,
        *EDITOR_READS,
        *NO_ROLE,
        *OWN_DATA,
        *UNDECLARED,
        *ASSISTANT_WORK,
    }
    assert named <= set(classes)


def test_a_new_operation_needs_no_new_line_in_a_list():
    class Operation:
        scopes = frozenset({"shelf:read"})
        effect = "read"

    rights = role_rights([Operation()], {"shelf:read": "user"})
    assert all(rights[role] == ("shelf:read",) for role in ROLES)
