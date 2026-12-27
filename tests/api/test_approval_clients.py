"""A person's own act counts only over the client of their page (ARBORA-OPS-R918.27)."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import replace
from functools import cache
from types import SimpleNamespace, UnionType
from typing import Annotated, Any, TypeAliasType, Union, get_args, get_origin

import medulla.generated.models as contract
import pytest
from medulla.decision_client import param
from pydantic import BaseModel
from test_inner_calls import CREATE, RULE, _Host, service_session
from test_invoke_contract import caller as made_caller
from test_invoke_contract import operation, run, setup_services

from arbora.access.approval_clients import check_approval_clients
from arbora.api.errors import ArboraErrorCode, _projected_details
from arbora.api.http.auth import AmbientHTTPAuthenticator
from arbora.api.invoke.attended import attended_refusal, with_own_client
from arbora.api.invoke.personal_acts import (
    CARRIERS,
    FREE_INNER_ACTIONS,
    FREE_VALUES,
    PERSONAL_OPERATIONS,
    STATES_AN_APPROVAL,
    content_refusal,
    inner_action,
    is_personal,
)
from arbora.api.invoke.plan import _only_a_person
from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.api.invoke.rule_kinds import RULE_OPERATIONS
from arbora.api.invoke.steps import AnonymousCaller
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Confirm, Effect, PrincipalRule, Registry
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import AGENT_RUN, RunOriginRegistry, asked_over
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.operation_result import OpError
from arbora.security.proposer import client_of
from arbora.security.session import GraphSession, use_session

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.27")

TOGGLE = "fleet.tools.toggle"
#: The same kind of change, which people are offered (the toggle is arbora's own now).
ENABLE = "fleet.server.enable"


def caller(**facts: Any) -> Any:
    """The caller of one request, as the HTTP adapter makes it."""
    return made_caller(**{"own_request": True, **facts})


def session(client: str = "") -> GraphSession:
    actor = ActorContext(
        actor_id="sub-ann",
        actor_type=ActorType.HUMAN,
        tenant_id="t1",
        authenticated=True,
        roles=("kg:read",),
        asked_through=client,
        used_by=SessionUse.REQUEST,
    )
    return GraphSession(
        actor=actor,
        tenant="t1",
        scopes=frozenset({"kg:read"}),
        audience="arbora",
        policy_version="1",
    )


@pytest.mark.parametrize(
    ("claims", "client"),
    [
        ({"azp": "page"}, "page"),
        ({"azp": "page", "client_id": "page"}, "page"),
        ({"azp": "page", "client_id": "agent-app"}, ""),
        ({"client_id": "page"}, ""),
        ({"cid": "page"}, ""),
        ({"azp": ["page"]}, ""),
        ({"azp": "page", "act": {"sub": "agent"}}, ""),
        ({}, ""),
    ],
)
def test_only_a_plain_token_names_its_client(
    claims: dict[str, Any], client: str
) -> None:
    assert client_of({"sub": "sub-ann", **claims}) == client


async def test_each_request_carries_the_client_of_its_own_token() -> None:
    """The same person, over two clients, at the same time."""

    async def verified(request: Any) -> GraphSession:
        await asyncio.sleep(0)
        return session(request.client_name)

    async def who(client: str) -> str:
        request: Any = SimpleNamespace(
            scope={},
            cookies={},
            client_name=client,
            headers=SimpleNamespace(
                get=lambda *_: "", getlist=lambda _: ["Bearer token"]
            ),
        )
        authority = AmbientHTTPAuthenticator(session_for_request=verified)
        return (await authority.authenticate(request)).client

    names = ["page", "agent-app", "", "page"]
    assert await asyncio.gather(*map(who, names)) == names


def test_what_an_agent_run_asks_for_never_carries_the_client_of_the_page() -> None:
    page = session("page")
    assert (asked_over(page), asked_over(session())) == ("page", "")
    with (
        use_session(page),
        RunOriginRegistry().agent_run_origin_scope(page, "web", "run"),
    ):
        assert asked_over(page) == AGENT_RUN
        inside = with_own_client(
            "approvals.decide", {}, caller(client="page"), nested=False
        )
        assert inside.client == ""


@pytest.mark.parametrize(
    ("op_id", "nested", "client"),
    [
        ("approvals.decide", False, "page"),
        # They say whether this person could decide over this client.
        ("approvals.get", False, "page"),
        ("approvals.list", False, "page"),
        ("approvals.get", True, ""),
        (TOGGLE, False, "page"),
        # It tells the person whether they could decide.
        ("approvals.get", False, "page"),
        # Nothing that calls another operation passes the client on.
        ("approvals.decide", True, ""),
        ("commands.execute", False, ""),
        ("fleet.call", False, ""),
    ],
)
def test_only_the_asked_operation_sees_the_client(
    op_id: str, nested: bool, client: str
) -> None:
    asked = caller(client="page")
    assert with_own_client(op_id, {}, asked, nested=nested).client == client


def test_no_other_read_learns_which_program_asks() -> None:
    """Only the reads about approvals say whether this person can decide here."""
    asked, seen = caller(client="page"), set()
    assert asked.own_request
    reads = [op.id for op in get_registry() if op.effect == Effect.READ]
    for op_id in reads:
        inside = with_own_client(op_id, {}, asked, nested=False)
        if inside.client or inside.own_request:
            seen.add(op_id)
    assert seen == {"approvals.get", "approvals.list"} and len(reads) > 100


#: A second factor entered just now; the test fills in the time when it runs.
NOW = -1


def _entered(facts: dict[str, Any]) -> dict[str, Any]:
    now = int(time.time() * 1000)
    return {name: now if value == NOW else value for name, value in facts.items()}


@pytest.mark.parametrize(
    ("clients", "facts", "allowed"),
    [
        (["page"], {"client": "page"}, True),
        (["page"], {"client": "agent-app"}, False),
        (["page"], {}, False),
        (["page"], {"mfa_at_ms": NOW}, True),
        ([], {"client": "page"}, False),
        ([], {"mfa_at_ms": 1}, False),
        ([], {"mfa_at_ms": NOW}, True),
    ],
)
def test_a_change_of_what_is_trusted_is_a_persons_own_act(
    monkeypatch: pytest.MonkeyPatch,
    clients: list[str],
    facts: dict[str, Any],
    allowed: bool,
) -> None:
    services, runtime, *_ = setup_services(operation(id=TOGGLE))
    monkeypatch.setattr(services.config, "auth_approval_clients", clients)
    answer = run(services, supplied=caller(**_entered(facts)), op_id=TOGGLE)
    if allowed:
        assert not (isinstance(answer, OpError) and answer.code == "POLICY_DENIED")
        return
    assert isinstance(answer, OpError) and answer.code == "POLICY_DENIED"
    assert answer.details["reason"] == "approval_client_unknown"
    assert not runtime.calls


#: Who else could ask, beside the operator on their own page.
NOT_THE_OPERATOR: dict[str, dict[str, Any]] = {
    "a program": {"client": ""},
    "the client of an agent": {"client": "agent-app"},
    "a delegated agent": {"client": "page", "delegated": True},
    "a service": {"client": "page", "principal_kind": "service"},
    "an agent": {"client": "page", "principal_kind": "agent"},
}


REFUSED_TO_OTHERS = {"POLICY_DENIED", "PRINCIPAL_NOT_ALLOWED", "UNAUTHENTICATED"}


@pytest.mark.spec("ARBORA-OPS-R918.43")
@pytest.mark.parametrize("op_id", sorted(RULE_OPERATIONS))
@pytest.mark.parametrize("way", [*NOT_THE_OPERATOR, "a run", "a schedule"])
def test_only_the_operator_in_person_changes_an_approval_rule(
    monkeypatch: pytest.MonkeyPatch, op_id: str, way: str
) -> None:
    served = get_registry().get(op_id)
    assert served is not None
    asked = operation(id=op_id, principals=served.principals, confirm=served.confirm)
    services, runtime, *_ = setup_services(asked)
    monkeypatch.setattr(services.config, "auth_approval_clients", ["page"])

    def answer(**facts: Any) -> Any:
        """The call, and when it is only previewed, the call with that plan."""
        who = caller(**{"client": "page", **facts})
        first = run(services, supplied=who, op_id=op_id)
        if isinstance(first, OpError):
            return first
        ref = first.details["plan_ref"]
        return run(services, supplied=who, op_id=op_id, plan_ref=ref)

    in_person = answer()
    assert getattr(in_person, "code", "OK") not in REFUSED_TO_OTHERS, in_person
    carried_out = len(runtime.calls)
    if way in NOT_THE_OPERATOR:
        refused = answer(**NOT_THE_OPERATOR[way])
    else:
        # A schedule starts an agent run in the session of the person who made it.
        origin = {"a run": "web", "a schedule": "schedule"}[way]
        page = session("page")
        with (
            use_session(page),
            RunOriginRegistry().agent_run_origin_scope(page, origin, "run"),
        ):
            refused = answer()
    assert isinstance(refused, OpError), refused
    assert refused.code in REFUSED_TO_OTHERS, refused
    assert len(runtime.calls) == carried_out


#: What an operation changes trust, rights, admission or an approval by its name or scope.
CHANGES_TRUST = re.compile(
    "accept|adopt|admit|allow|approv|bind|certif|confirm|decide|elevat|enabl|enrol|grant"
    "|mode|polic|promot|register|review|role|rule|share|toggle|trust",
    re.IGNORECASE,
)
TRUST_SCOPES = frozenset(
    {"approvals:decide", "federation:admin", "fleet:control", "identity:admin"}
    | {"ops:admin", "rbac:approve-elevation", "rbac:elevation", "registry:write"}
    | {"security:admin"}
)
JUDGEMENT = "records a judgement and calls nobody a person; a known limit"
OWN_THING = "the owner decides about a thing of their own"
RUN_STEP = "the process checks an approval that a person gave before"
STORED = "stores a description that opens nothing"
DEPLOY = "a confirmed plan whose steps are governed calls of their own"
MONEY = "waits for the approval of a money operation"
NAME_ONLY = "the word has another meaning here"
#: Operations with such a name or scope that are not a person's own act, and why.
NOT_ATTENDED = {
    "access.elevation.request": "asks for an elevation; a person approves it",
    "agents.certify": JUDGEMENT,
    "approvals.decide": "the approval check judges the client itself",
    "approvals.digest.send": "sends a list and decides nothing",
    "approvals.receipt.spend": RUN_STEP,
    "approvals.step.admit": RUN_STEP,
    "approvals.step.report": RUN_STEP,
    "bus.register": "a session names itself and gets no right",
    "capacity.adjust.apply": DEPLOY,
    "dashboard.share": OWN_THING,
    "decide.commit": JUDGEMENT,
    "deploy.placement.apply": DEPLOY,
    "deploy.promotions.apply": DEPLOY,
    "eg.coordination.ActionRegister": STORED,
    "eg.coordination.IssueHostStartGrant": "a host process proves its own start",
    "eg.coordination.ProcessModelDeploy": NAME_ONLY,
    "eg.coordination.ProcessModelImport": NAME_ONLY,
    "eg.coordination.SubmitAdmittedRequest": RUN_STEP,
    "eg.graph.ArchitectureModelImport": NAME_ONLY,
    "eg.graph.BusRegister": "a session names itself and gets no right",
    "approvals.bypass.off": "only takes the mode of the caller away",
    "eg.graph.PolicyEvolution": JUDGEMENT,
    "eg.ingestion.QualityRulePut": STORED,
    "eg.messaging.BindQueue": NAME_ONLY,
    "eg.messaging.PublishConfirmed": NAME_ONLY,
    "eg.messaging.UnbindQueue": NAME_ONLY,
    "eg.reasoning.RunTemporalRules": NAME_ONLY,
    "eg.storage.DataProductRegister": STORED,
    "federation.sources.unshare": "takes a right away",
    "fleet.catalog.refresh": DEPLOY,
    "fleet.deploy_watch.dispatch": DEPLOY,
    "fleet.reconcile.run": DEPLOY,
    "fleet.city.edit_layer.put": NAME_ONLY,
    "harness.evolution.adopt": "only a service may call it, never a person's login",
    "inventory.endpoints.transition": DEPLOY,
    "market.order.confirm": MONEY,
    "order.proposal.confirm": MONEY,
    "quality.rule.put": STORED,
    "roles.instances.create": "binds a template and grants no scope of its own",
    "roles.instances.update": "only narrows a binding",
    "semantic.bindings.bind": NAME_ONLY,
    "semantic.bindings.unbind": NAME_ONLY,
}


def test_no_operation_that_changes_trust_is_forgotten() -> None:
    """An operation that destroys or administers waits for an approval or for a second
    factor already. Every other one is on the list, or is named here with the reason."""
    served = list(get_registry())
    known = PERSONAL_OPERATIONS | set(FREE_INNER_ACTIONS) | set(FREE_VALUES)
    assert {op.id for op in served} >= known
    assert not PERSONAL_OPERATIONS & set(FREE_INNER_ACTIONS)
    found = {
        op.id
        for op in served
        if op.effect is Effect.WRITE
        and op.confirm is not Confirm.CONSOLE
        and (CHANGES_TRUST.search(op.id) or TRUST_SCOPES & op.scopes)
    }
    assert found - known == set(NOT_ATTENDED)


TAKES_AWAY = "ends or removes something and gives nobody a right"
#: What the bypass covers although its name, scope or rule sounds like a person's own act.
COVERED = {
    **NOT_ATTENDED,
    "a2a.peer.delete": TAKES_AWAY,
    "apps.retire_connector": TAKES_AWAY,
    "browser.revoke_lease": TAKES_AWAY,
    "capacity.lease.revoke": TAKES_AWAY,
    "deploy.manifest.apply": DEPLOY,
    "orders.paper_submit": "an order of a trial account without money",
    "roles.instances.retire": TAKES_AWAY,
    "schedules.delete": TAKES_AWAY,
}


def _sounds_personal(op: Any) -> bool:
    """Whether an operation could be an act that a person does themselves."""
    by_person = op.principals is PrincipalRule.HUMAN_UNDELEGATED
    return any(
        (
            CHANGES_TRUST.search(op.id),
            TRUST_SCOPES & op.scopes,
            op.effect is Effect.ADMIN,
            op.confirm is Confirm.CONSOLE,
            by_person and op.confirm is not Confirm.NONE,
        )
    )


def _id(op: Any) -> str:
    return op.id


def _by_bypass(op: Any) -> bool:
    """Whether the bypass answers for a change with this operation."""
    grant = {"pays": "", "only_a_person": "", "op_id": op.id, "effect": op.effect.value}
    return op.effect is not Effect.READ and not _only_a_person(grant)


@pytest.mark.spec("ARBORA-OPS-R918.29.3")
def test_the_bypass_covers_no_act_that_a_person_does_themselves() -> None:
    """A new operation of this kind is red here until somebody classes it."""
    covered = [op for op in get_registry() if _by_bypass(op)]
    assert not {op.id for op in covered} & PERSONAL_OPERATIONS
    assert not [op.id for op in covered if op.effect is Effect.ADMIN]
    assert not set(map(_id, filter(_sounds_personal, covered))) - set(COVERED)


@cache
def _contract() -> dict[str, Any]:
    """Every name of the contract; the client loads a model when it is first used."""
    return {name: getattr(contract, name) for name in dir(contract)}


def _members(annotation: Any) -> list[Any]:
    if isinstance(annotation, TypeAliasType):
        return _members(annotation.__value__)
    if get_origin(annotation) is Annotated:
        return _members(get_args(annotation)[0])
    if get_origin(annotation) in (Union, UnionType):
        return [part for each in get_args(annotation) for part in _members(each)]
    return [annotation]


def _models(model: Any, name: str) -> list[Any]:
    """The models that the field ``name`` of ``model`` can hold."""
    model.model_rebuild(_types_namespace=_contract())
    held = model.model_fields.get(name)
    parts = _members(held.annotation) if held is not None else []
    return [
        part for part in parts if isinstance(part, type) and issubclass(part, BaseModel)
    ]


def _name_of(model: Any, tags: tuple[str, ...]) -> str:
    model.model_rebuild(_types_namespace=_contract())
    tag = next((name for name in tags if name in model.model_fields), "")
    named = get_args(model.model_fields[tag].annotation) if tag else ()
    return named[0] if len(named) == 1 else ""


def _inner_actions(method: str) -> set[str]:
    """Every action that the contract of ``method`` can hold inside."""
    actions = set()
    params = _models(getattr(contract, f"Method{method}"), "params")
    choices = [choice for each in params for choice in _models(each, "op")]
    for choice in choices if len(choices) > 1 else []:
        action = _name_of(choice, ("op", "operation"))
        field, tag = {
            "learn": ("write", "write"),
            "writeback": ("computation", "kind"),
        }.get(action, ("", ""))
        deeper = _models(choice, field) if field else []
        named = {f"{action}.{_name_of(each, (tag,))}" for each in deeper}
        actions |= named or {action}
    return actions


#: The personal inner actions of each method with one.
PERSONAL_INSIDE = {
    "eg.cluster.FleetCatalog": "set_override clear_override",
    "eg.coordination.DecisionLog": "approve approve_rule harness_adoption learn.move_pointer"
    " learn.record_policy_review policy_activation promote_rule review revoke_rule"
    " writeback.approve",
    "eg.coordination.HarnessEdit": "transition",
    "eg.ingestion.ClassificationClaim": "promote reject",
    "eg.ingestion.Glossary": "review_description transition",
    "eg.ingestion.SourceConnectionControl": "delete put",
    "eg.ingestion.SourceMappingControl": "approve",
    "eg.ingestion.Stewardship": "apply assign certify review revoke set_trust_flag",
    "eg.security.GovernedChange": "approve",
    "eg.security.RbacElevation": "approve",
    "eg.storage.ConnectorPack": "approve_source attest_self_served_catalog bind describe",
}
#: The other methods with actions inside: none of these changes trust, rights, admission
#: or an approval. A new action in one of them needs a decision here.
NOTHING_PERSONAL_INSIDE = {
    "eg.coordination.AssistantProfile": "get_document_set get_profile list_document_sets list_profiles"
    " put_document_set put_profile",
    "eg.coordination.Claims": "advance compile_artifact get propose proven_claims record_evidence",
    "eg.coordination.CorrectionRecord": "get nearest outcomes record",
    "eg.coordination.FailureIngest": "get ingest mark_addressed",
    "eg.coordination.FeatureLedger": "close get open plan",
    "eg.coordination.FrictionReport": "get group report transition",
    "eg.coordination.KnowledgeCuration": "inputs metrics propose status",
    "eg.coordination.KnowledgeFlag": "get list raise resolve",
    "eg.coordination.Loops": "beacon claim file_gap get mine offer ratchet record_sample release"
    " settle",
    "eg.coordination.ObservationState": "get put",
    "eg.coordination.Participant": "add_member complete_derivation put put_scope set_observation",
    "eg.coordination.SkillTelemetry": "ingest measures peers rank traces_by_eval",
    "eg.coordination.Usage": "append put_price read",
    "eg.coordination.WorkflowRegistry": "read register timetable",
    "eg.graph.DomainPack": "preview run",
    "eg.graph.PolicyEvolution": "commit_capture commit_policy_evaluation commit_training_run get"
    " put_capability register_model_policy_version",
    "eg.graph.SchemaProjections": "list put",
    "eg.ingestion.DashboardAsset": "delete get grant restore revoke save share",
    "eg.ingestion.GoalControl": "cancel create finish run",
    "eg.ingestion.SemanticEnrich": "card classify fit_topics project rank_proposals",
    "eg.ingestion.SemanticIndex": "admit_binding admit_source_page admit_source_reconcile"
    " admit_source_record admit_source_replacement binding"
    " claim_stage_leases complete_generation_stage complete_sql_source_stage"
    " complete_stage drop_binding get_binding_request install_model_config"
    " list_bindings live_generation record_probe_measurement refresh_binding"
    " release_stage_lease replay_completed_sql_source_stage"
    " sql_source_manifest stage_status subscribe_stage_consumer"
    " transition_binding validate_stage_lease",
    "eg.query.EdgeIndex": "create drop refresh status",
    "eg.storage.AgentComponent": "admit_skill_upgrade content current edit_skill_source export_blueprint"
    " history import_blueprint publish record_source_effect render retire"
    " search status store_proposal verify_render",
    "eg.storage.AgentGraph": "current history publish retire status",
    "eg.storage.AgentLibrary": "current get history list publish retire status",
    "eg.storage.AgentTemplate": "current history instantiate list publish retire status",
    "eg.storage.ConceptLineage": "add_edge claim read",
    "eg.storage.WriteBack": "create get receipts record_attempt record_reconciliation",
}


def test_every_inner_action_of_an_engine_method_is_judged() -> None:
    """The list comes from the engine's contract, so a new action fails here first."""
    inside = {
        op.id: _inner_actions(op.id.rsplit(".", 1)[1])
        for op in get_registry()
        if op.id.startswith("eg.") and op.effect is Effect.WRITE
    }
    inside = {op_id: actions for op_id, actions in inside.items() if actions}
    judged: dict[str, set[str]] = {
        op_id: set(free) | set(PERSONAL_INSIDE[op_id].split())
        for op_id, free in FREE_INNER_ACTIONS.items()
    }
    judged |= {
        op_id: set(names.split()) for op_id, names in NOTHING_PERSONAL_INSIDE.items()
    }
    assert inside == judged
    assert not any(
        free & set(PERSONAL_INSIDE[op_id].split())
        for op_id, free in FREE_INNER_ACTIONS.items()
    )


@pytest.mark.parametrize(
    ("params", "action"),
    [
        ({"op": {"op": "commit"}}, "commit"),
        ({"op": {"operation": "approve"}}, "approve"),
        (
            {"op": {"op": "learn", "write": {"write": "run_outcome"}}},
            "learn.run_outcome",
        ),
        (
            {"op": {"op": "writeback", "computation": {"kind": "list"}}},
            "writeback.list",
        ),
        ({"op": {"op": "writeback"}}, "writeback."),
        ({"op": {"op": "commit", "operation": "list"}}, ""),
        ({"op": {"op": ["commit"]}}, ""),
        ({"op": "commit"}, ""),
        ({}, ""),
        (None, ""),
    ],
)
def test_an_inner_action_that_cannot_be_read_is_personal(
    params: Any, action: str
) -> None:
    assert inner_action(params) == action
    free = action in FREE_INNER_ACTIONS["eg.coordination.DecisionLog"]
    assert is_personal("eg.coordination.DecisionLog", params) is not free


OVERRIDE = {
    "op": "set_override",
    "request": {
        "component_id": "mcp:shop/tool/erase",
        "value": {"field": "enabled", "enabled": True},
    },
}
#: The promotion of a skill to a tier, as each operation passes it to the engine.
TIER_REVIEW = {"params": [param("tier_review", "text", "{}")]}
#: What an operation of arbora does, as the engine method it sends to.
SIDE_DOORS = [
    ("eg.cluster.FleetCatalog", {"op": OVERRIDE}),
    ("eg.coordination.DecisionLog", {"op": {"op": "policy_activation"}}),
    (
        "eg.coordination.DecisionLog",
        {"op": {"op": "writeback", "computation": {"kind": "approve"}}},
    ),
    (
        "eg.coordination.DecisionLog",
        {"op": {"op": "learn", "write": {"write": "record_policy_review"}}},
    ),
    ("eg.security.GovernedChange", {"op": {"op": "approve"}}),
    ("eg.ingestion.SourceConnectionControl", {"op": {"operation": "put"}}),
    ("eg.ingestion.Stewardship", {"op": {"op": "set_trust_flag"}}),
    (
        "catalog.trust_flag.set",
        {"asset": "urn:table", "flag": "endorsement", "reason": "reviewed"},
    ),
    (
        "ingest.sources.connections.create",
        {"provider": "files", "label": "Files", "credential_ref": "env://FILES_KEY"},
    ),
    ("eg.ingestion.ProposalDecide", {"request": {"decision": "approve"}}),
    (
        "eg.coordination.HarnessEdit",
        {"op": {"op": "transition", "edit_id": "edit:1", "event": "ship"}},
    ),
    ("skills.tier.promote", {"request": TIER_REVIEW}),
    ("skills.canary.decide", {"request": TIER_REVIEW}),
    ("eg.query.Decide", {"request": TIER_REVIEW}),
]


def _asked(
    monkeypatch: pytest.MonkeyPatch, op_id: str, params: dict[str, Any], client: str
) -> tuple[Any, bool]:
    """The answer to one engine method, and whether the engine was asked."""
    served = next(op for op in get_registry() if op.id == op_id)
    services, runtime, *_ = setup_services(
        served, schema_validate=lambda _ref, given: given
    )
    monkeypatch.setattr(services.config, "auth_approval_clients", ["page"])
    answer = run(
        services,
        supplied=caller(client=client, effective_scopes=served.scopes),
        op_id=op_id,
        params=params,
        idempotency_key="one",
    )
    return answer, bool(runtime.calls)


@pytest.mark.parametrize(("op_id", "params"), SIDE_DOORS)
@pytest.mark.parametrize("client", ["page", "agent-app", ""])
def test_the_engine_method_of_a_personal_act_is_one_too(
    monkeypatch: pytest.MonkeyPatch, op_id: str, params: dict[str, Any], client: str
) -> None:
    answer, asked = _asked(monkeypatch, op_id, params, client)
    assert asked is (client == "page"), answer
    if not asked:
        assert answer.details["reason"] == "approval_client_unknown"


@pytest.mark.parametrize("client", ["page", "agent-app", ""])
def test_an_inner_action_that_nobody_knows_yet_gets_a_plan_first(
    monkeypatch: pytest.MonkeyPatch, client: str
) -> None:
    """It may remove something, so it is asked about, and it is a personal act besides."""
    unknown = {"op": {"op": "a_new_action"}}
    answer, asked = _asked(monkeypatch, "eg.coordination.DecisionLog", unknown, client)
    assert answer.code == "CONFIRMATION_REQUIRED" and not asked
    assert is_personal("eg.coordination.DecisionLog", unknown)


def test_a_free_inner_action_needs_no_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """A run commits its decisions through the same method."""
    commit = {"op": {"op": "commit"}}
    answer, asked = _asked(monkeypatch, "eg.coordination.DecisionLog", commit, "")
    assert asked, answer


@pytest.mark.parametrize("way", ["client", "factor"])
@pytest.mark.parametrize("inside", ["approvals.decide", ENABLE])
def test_a_command_carries_no_approval_and_no_change_of_trust(
    monkeypatch: pytest.MonkeyPatch, way: str, inside: str
) -> None:
    """The whole pipeline: the person's own command calls the operation inside."""
    host = _Host({"workflows.create": RULE}, clients=frozenset({"page"}))
    ref = host.planned("workflows.create", CREATE)
    wanted = {"commands.execute", inside}
    services = replace(
        host.services,
        registry=Registry([op for op in get_registry() if op.id in wanted]),
        external_effect_operations=frozenset(wanted),
        native_idempotency={},
    )
    monkeypatch.setattr(services.config, "auth_approval_clients", ["page"])
    item = host.leases.rows[approval_id_for(ref)]
    decision = {
        "approval_id": item["lease_id"],
        "decision": "approved",
        "plan_digest": item["grant"]["request_digest"],
        "reason": "reviewed",
    }
    host.runtime.bindings["now_ms"] = host.leases.clock
    deciding = inside == "approvals.decide"
    arguments = decision if deciding else {"name": "shop"}
    now = host.leases.clock() if deciding else int(time.time() * 1000)
    came: dict[str, Any] = {"client": "page", "credential_kind": "bearer"}
    if way == "factor":
        came = {"mfa_at_ms": now, "credential_kind": "session"}
    scopes = frozenset({"registry:read", "approvals:decide", "fleet:control"})
    person = caller(
        principal="person:ed",
        effective_scopes=scopes,
        engine_claims={
            "principal": "person:ed",
            "tenant": "tenant:one",
            "roles": ["editors"],
            "scopes": sorted(scopes),
            "policy_version": "revision:one",
            "delegation": False,
        },
        session=service_session("person:ed"),
        **came,
    )
    before = dict(item)
    answer = run(
        services,
        op_id="commands.execute",
        params={"command": inside, "args": arguments},
        supplied=person,
        idempotency_key="one",
    )
    assert isinstance(answer, OpError), answer
    assert answer.details["reason"] == "approval_client_unknown"
    assert host.leases.rows[approval_id_for(ref)] == before
    assert host.records.rows == {}
    if deciding:
        direct = run(
            services,
            op_id=inside,
            params=decision,
            supplied=person,
            idempotency_key="two",
        )
        assert direct.code == "OK" and len(host.records.rows) == 1


@pytest.mark.parametrize("name", ["the-host", "the-broker", "the-process", ""])
def test_a_client_of_the_host_itself_stops_the_start(name: str) -> None:
    config = RuntimeConfig()
    config.auth_approval_clients = ["page", name]
    config.oidc_client_id = "the-host"
    config.kg_identity_oauth2 = {"client_id": "the-process"}
    config.identity_broker_client_id = "the-broker"
    with pytest.raises(ValueError, match="AUTH_APPROVAL_CLIENTS"):
        check_approval_clients(config)


def test_a_waiting_caller_reads_who_approves_and_where() -> None:
    shown = {
        "reason": "approval_client_unknown",
        "next_step": "name the client of your approval page in AUTH_APPROVAL_CLIENTS",
        "approval_id": "action_approval:plan:1",
        "approver_roles": ["operator"],
        "where": "approvals.decide, or the console approvals inbox",
        "action_class": "fleet.call:shop:erase",
    }
    code = ArboraErrorCode.APPROVAL_REQUIRED
    assert _projected_details(code, {**shown, "arguments": {"id": 7}}) == shown
    assert _projected_details(code, {"next_step": "see https://a.example/?k=1"}) == {}


APPROVAL = {"record_id": "r1", "reviewer_principal": "person:ann"}
STATED = [
    ("eg.coordination.DecisionLog", {"op": {"op": "commit", "approval": APPROVAL}}),
    ("eg.coordination.DecisionLog", {"op": {"op": "commit", "approval": {}}}),
    ("eg.storage.DecisionCommit", {"request": {"approval": APPROVAL}}),
    ("eg.storage.DecisionCommit", {"request": "unreadable"}),
]


@pytest.mark.parametrize(("op_id", "params"), STATED)
@pytest.mark.parametrize("client", ["page", ""])
def test_nobody_states_who_approved_a_decision(
    monkeypatch: pytest.MonkeyPatch, op_id: str, params: dict[str, Any], client: str
) -> None:
    """Also not the person on their own page: the approver is the verified caller."""
    answer, asked = _asked(monkeypatch, op_id, params, client)
    assert not asked
    assert answer.code == "POLICY_DENIED"
    assert answer.details["reason"] == "stated_approval"


def test_a_service_does_not_state_an_approval_either() -> None:
    stated = {"request": {"approval": APPROVAL}}
    refusal = content_refusal("decide.commit", stated, ())
    assert refusal is not None and refusal.details["reason"] == "stated_approval"
    assert content_refusal("decide.commit", {"request": {"record": {}}}, ()) is None
    # The reference of an approval states nothing: the engine looks it up.
    named = {"request": {"approval": "approval:1"}}
    assert content_refusal("decide.commit", named, ()) is None


@pytest.mark.parametrize(
    ("flag", "personal"),
    [("warning", False), ("deprecation", False), ("endorsement", True), ("new", True)],
)
def test_only_a_person_endorses_an_asset(flag: str, personal: bool) -> None:
    assert is_personal("catalog.trust_flag.set", {"flag": flag}) is personal


def test_no_request_of_the_engine_states_who_approved() -> None:
    """From the engine's contract: a new field of that kind fails here first."""
    holders = {
        name
        for name, model in _contract().items()
        if isinstance(model, type) and issubclass(model, BaseModel)
        for field in model.model_fields.values()
        if "RecordedApproval" in str(field.annotation)
    }
    # The log entry is what the engine answers.
    assert holders == {"DecisionLogEntry"}
    assert set(STATES_AN_APPROVAL) == {"decide.commit", *(op_id for op_id, _ in STATED)}


def _inside(op_id: str, method: Any) -> dict[str, Any]:
    if op_id == "eg.cluster.BranchWrite":
        return {"mutation": method}
    envelope = {"mutation": {"operations": [NEW_NODE_STEP, {"method": method}]}}
    field = CARRIERS[op_id]
    return {field: [envelope] if field.endswith("s") else envelope}


NEW_NODE = {
    "method": "CreateNodeIfAbsent",
    "params": {"node_id": "n1", "method": "a plain value"},
}
NEW_NODE_STEP = {"ordinal": 0, "method": NEW_NODE}
EVERY = tuple(get_registry())
NOT_CARRIED: dict[str, Any] = {
    "an approval": {"method": "GovernedChange", "params": {"op": {"op": "approve"}}},
    "a server": {"method": "RegisterServer", "params": {}},
    "a stated approval": {
        "method": "DecisionLog",
        "params": {"op": {"op": "commit", "approval": APPROVAL}},
    },
    "an administrator's call": {"method": "Backup", "params": {}},
    "a service's call": {"method": "RebalancePlan", "params": {}},
    "what replaces a node": {"method": "AddNode", "params": {"node_id": "n1"}},
    "another carrier": {"method": "BranchWrite", "params": {"mutation": NEW_NODE}},
    "a method that is not served": {"method": "NoSuchMethod", "params": {}},
    "no name": {"params": {}},
    "text": "AddNode",
    "nothing": None,
}


@pytest.mark.parametrize("op_id", sorted(CARRIERS))
@pytest.mark.parametrize("method", NOT_CARRIED.values(), ids=NOT_CARRIED)
def test_an_engine_method_carries_only_ordinary_calls(op_id: str, method: Any) -> None:
    """Whoever asks: such a method is called itself."""
    refusal = content_refusal(op_id, _inside(op_id, method), EVERY)
    assert refusal is not None and refusal.code == "POLICY_DENIED"
    assert refusal.details["reason"] == "direct_call_required"


@pytest.mark.parametrize("op_id", sorted(CARRIERS))
def test_an_engine_method_carries_an_ordinary_call(op_id: str) -> None:
    assert content_refusal(op_id, _inside(op_id, NEW_NODE), EVERY) is None
    assert content_refusal(op_id, {}, EVERY) is not None


@pytest.mark.parametrize("op_id", sorted(CARRIERS))
def test_a_refused_carrier_never_reaches_the_engine(
    monkeypatch: pytest.MonkeyPatch, op_id: str
) -> None:
    inside = _inside(op_id, NOT_CARRIED["an approval"])
    answer, asked = _asked(monkeypatch, op_id, inside, "page")
    assert not asked
    assert answer.details["reason"] == "direct_call_required"


def _words() -> dict[str, set[str]]:
    """Each model of the contract with the names that its fields use."""
    models = {
        name: model
        for name, model in _contract().items()
        if isinstance(model, type) and issubclass(model, BaseModel) and name != "Method"
    }
    return {
        name: set(re.findall(r"\w+", str([f.annotation for f in _fields(model)])))
        for name, model in models.items()
    }


def _fields(model: type[BaseModel]) -> list[Any]:
    return list(model.model_fields.values())


def test_every_method_that_carries_others_is_known() -> None:
    """From the engine's contract: each parameter that can hold a whole method."""
    words = _words()
    holders = {name for name, used in words.items() if "MethodGovernedChange" in used}
    while more := {name for name, used in words.items() if used & holders} - holders:
        holders |= more
    methods = {name[6:-6] for name in holders if re.fullmatch("Method.+Params", name)}
    assert methods == {op_id.rpartition(".")[2] for op_id in CARRIERS}


def _local(**facts: Any) -> AnonymousCaller:
    whole = {
        "principal": "anonymous",
        "tenant": "local",
        "effective_scopes": frozenset({"fleet:control"}),
        "engine_claims": {},
        "principal_kind": "anonymous",
        "authenticated": False,
        "delegated": False,
        "credential_kind": "none",
        "policy_revision": "no-auth",
        "own_request": True,
        "admission": "page",
    }
    return AnonymousCaller(**{**whole, **facts})


#: What only the person does, each through another door.
PERSONAL = [
    (TOGGLE, {}),
    ("eg.coordination.DecisionLog", {"op": {"op": "writeback"}}),
    ("eg.ingestion.SourceConnectionControl", {"op": {"operation": "put"}}),
]


@pytest.mark.parametrize(("op_id", "params"), PERSONAL)
@pytest.mark.parametrize(
    ("facts", "nested", "allowed"),
    [
        ({}, False, True),
        ({"admission": "secret"}, False, False),
        ({"admission": "open"}, False, False),
        ({"admission": ""}, False, False),
        ({"own_request": False}, False, False),
        ({}, True, False),
    ],
)
def test_without_sign_in_only_the_local_page_carries_out_a_personal_act(
    op_id: str, params: Any, facts: dict[str, Any], nested: bool, allowed: bool
) -> None:
    asked = with_own_client(op_id, params, _local(**facts), nested=nested)
    refusal = attended_refusal(op_id, params, asked, RuntimeConfig())
    assert (refusal is None) is allowed
    if refusal is not None:
        assert refusal.code == "POLICY_DENIED"
        assert refusal.details["reason"] == "local_page_required"


def test_without_sign_in_an_agent_run_never_counts_as_the_person() -> None:
    """The run holds the admission of the page that started it, and it does not help."""
    local = session()
    with (
        use_session(local),
        RunOriginRegistry().agent_run_origin_scope(local, "web", "run"),
    ):
        asked = with_own_client(TOGGLE, {}, _local(), nested=False)
        refusal = attended_refusal(TOGGLE, {}, asked, RuntimeConfig())
        assert refusal is not None
        assert refusal.details["reason"] == "local_page_required"
        assert attended_refusal("runs.list", {}, asked, RuntimeConfig()) is None


@pytest.mark.parametrize("admission", ["page", "secret", None])
async def test_the_request_itself_says_how_it_was_admitted(
    monkeypatch: pytest.MonkeyPatch, admission: str | None
) -> None:
    from arbora.security import anonymous

    def checked(scope: dict[str, Any]) -> None:
        scope.pop("arbora.admission", None)
        if admission:
            scope["arbora.admission"] = admission

    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "none")
    monkeypatch.setattr(anonymous, "validate_request", checked)

    async def local(_request: Any) -> GraphSession:
        return anonymous.session()

    request: Any = SimpleNamespace(
        # What the client side puts there does not count.
        scope={"arbora.admission": "page"},
        cookies={},
        headers=SimpleNamespace(get=lambda *_: "", getlist=lambda _: []),
    )
    authority = AmbientHTTPAuthenticator(session_for_request=local)
    found = await authority.authenticate(request)
    assert isinstance(found, AnonymousCaller)
    assert found.admission == (admission or "")
