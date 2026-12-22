"""A person's own act counts only over the client of their page (ARBORA-OPS-R918.27)."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from test_inner_calls import CREATE, RULE, _Host, service_session
from test_invoke_contract import caller as made_caller
from test_invoke_contract import operation, run, setup_services

from arbora.access.approval_clients import check_approval_clients
from arbora.api.errors import ArboraErrorCode, _projected_details
from arbora.api.http.auth import AmbientHTTPAuthenticator
from arbora.api.invoke.attended import ATTENDED_OPERATIONS, with_own_client
from arbora.api.invoke.plan import approval_id_for
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Confirm, Effect, Registry
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import AGENT_RUN, RunOriginRegistry, asked_over
from arbora.security.actor_context import ActorContext, ActorType
from arbora.security.operation_result import OpError
from arbora.security.proposer import client_of
from arbora.security.session import GraphSession, use_session

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.27")

TOGGLE = "fleet.tools.toggle"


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
            "approvals.decide", caller(client="page"), nested=False
        )
        assert inside.client == ""


@pytest.mark.parametrize(
    ("op_id", "nested", "client"),
    [
        ("approvals.decide", False, "page"),
        (TOGGLE, False, "page"),
        # Nothing that calls another operation passes the client on.
        ("approvals.decide", True, ""),
        ("commands.execute", False, ""),
        ("fleet.call", False, ""),
    ],
)
def test_only_the_asked_operation_sees_the_client(
    op_id: str, nested: bool, client: str
) -> None:
    assert with_own_client(op_id, caller(client="page"), nested=nested).client == client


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
JUDGEMENT = (
    "records a judgement and calls nobody a person; the next version asks for one"
)
OWN_THING = "the owner decides about a thing of their own"
RUN_STEP = "the process checks an approval that a person gave before"
STORED = "stores a description that opens nothing"
DEPLOY = "runs what was approved, or changes capacity, and trusts nothing new"
MONEY = "waits for the approval of a money operation"
OWN_FACTOR = (
    "the person's own factor, which counts in a session of arbora's sign-in only"
)
NAME_ONLY = "the word has another meaning here"
#: Operations with such a name or scope that are not a person's own act, and why.
NOT_ATTENDED = {
    "access.elevation.request": "asks for an elevation; a person approves it",
    "access.share.grant": OWN_THING,
    "agents.certify": JUDGEMENT,
    "approvals.decide": "the approval check judges the client itself",
    "approvals.digest.send": "sends a list and decides nothing",
    "approvals.receipt.spend": RUN_STEP,
    "approvals.step.admit": RUN_STEP,
    "approvals.step.report": RUN_STEP,
    "bus.register": "a session names itself and gets no right",
    "capacity.adjust.apply": DEPLOY,
    "catalog.trust_flag.set": "a mark for readers that opens nothing",
    "curation.proposals.review": JUDGEMENT,
    "dashboard.share": OWN_THING,
    "decide.commit": JUDGEMENT,
    "deploy.ontology.import": DEPLOY,
    "deploy.placement.apply": DEPLOY,
    "deploy.promotions.apply": DEPLOY,
    "development.proposal.review": JUDGEMENT,
    "eg.cluster.FleetCatalog": STORED,
    "eg.coordination.ActionRegister": STORED,
    "eg.coordination.IssueHostStartGrant": "a host process proves its own start",
    "eg.coordination.ProcessModelDeploy": NAME_ONLY,
    "eg.coordination.ProcessModelImport": NAME_ONLY,
    "eg.coordination.SubmitAdmittedRequest": RUN_STEP,
    "eg.graph.ArchitectureModelImport": NAME_ONLY,
    "eg.graph.BusRegister": "a session names itself and gets no right",
    "eg.graph.PolicyEvolution": JUDGEMENT,
    "eg.ingestion.ProposalDecide": JUDGEMENT,
    "eg.ingestion.QualityRulePut": STORED,
    "eg.messaging.BindQueue": NAME_ONLY,
    "eg.messaging.PublishConfirmed": NAME_ONLY,
    "eg.messaging.UnbindQueue": NAME_ONLY,
    "eg.query.ApproveEntityLink": JUDGEMENT,
    "eg.reasoning.RunTemporalRules": NAME_ONLY,
    "eg.storage.DataProductRegister": STORED,
    "evolution.proposals.decide": JUDGEMENT,
    "federation.sources.unshare": "takes a right away",
    "fleet.catalog.refresh": DEPLOY,
    "fleet.city.edit_layer.put": NAME_ONLY,
    "harness.evolution.adopt": JUDGEMENT,
    "identity.self.mfa.totp.confirm": OWN_FACTOR,
    "identity.self.mfa.webauthn.register_begin": OWN_FACTOR,
    "identity.self.mfa.webauthn.register_finish": OWN_FACTOR,
    "ingest.drift.repair_approve": JUDGEMENT,
    "ingest.embedding.admit": NAME_ONLY,
    "inventory.endpoints.transition": DEPLOY,
    "market.order.confirm": MONEY,
    "ontology.portable.import": STORED,
    "order.proposal.confirm": MONEY,
    "policy.review.approve": "a receipt that only an attended policy operation uses",
    "quality.rule.put": STORED,
    "roles.instances.create": "binds a template and grants no scope of its own",
    "roles.instances.update": "only narrows a binding",
    "semantic.bindings.bind": NAME_ONLY,
    "semantic.bindings.unbind": NAME_ONLY,
    "skills.tier.promote": JUDGEMENT,
}


def test_no_operation_that_changes_trust_is_forgotten() -> None:
    """An operation that destroys or administers waits for an approval or for a second
    factor already. Every other one is on the list, or is named here with the reason."""
    served = list(get_registry())
    assert {op.id for op in served} >= ATTENDED_OPERATIONS
    found = {
        op.id
        for op in served
        if op.effect is Effect.WRITE
        and op.confirm is not Confirm.CONSOLE
        and (CHANGES_TRUST.search(op.id) or TRUST_SCOPES & op.scopes)
    }
    assert found - ATTENDED_OPERATIONS == set(NOT_ATTENDED)


@pytest.mark.parametrize("way", ["client", "factor"])
@pytest.mark.parametrize("inside", ["approvals.decide", TOGGLE])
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
    arguments = decision if deciding else {"id": "shop:erase", "enabled": True}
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
