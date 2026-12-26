"""Invocation contract fixtures are synthetic authorities, not provider qualification."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, Field

from arbora.access.approval_decision import ApprovalRefusal, Approved
from arbora.api.invoke import (
    InvokeServices,
    OpResult,
    VerifiedCaller,
    invoke,
)
from arbora.api.invoke.approval_rules import default_rules
from arbora.api.invoke.audit import EffectReservation, EffectRow
from arbora.api.invoke.plan import EgPlanStore
from arbora.api.policy.eunomia import PolicyGate
from arbora.api.registry import (
    AuditClass,
    Composite,
    Confirm,
    Effect,
    EgMethod,
    Executor,
    Idempotency,
    OpSpec,
    PrincipalRule,
    Registry,
    SubjectRef,
    Surface,
    Verb,
    eg_method_ref,
)
from arbora.core.settings import RuntimeConfig
from tests.api._catalog import catalog, method_row, scope_row
from tests.api._support import make_verified_caller
from tests.api.engine_replay import Replays


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: str = "object:one"
    value: int = 1
    payload: dict[str, Any] = Field(default_factory=dict)


caller = make_verified_caller("example:write")


def operation(**changes):
    fields = dict(
        id="example.write",
        verb=Verb.WRITE,
        summary="Fixture operation",
        examples=("fixture operation",),
        params=Params,
        result=Params,
        binding=Composite(handler="fixture.operation"),
        scopes=frozenset({"example:write"}),
        effect=Effect.WRITE,
        audit=AuditClass.EVENT,
        idempotency=Idempotency.KEY_REQUIRED,
        surfaces=frozenset(Surface),
    )
    fields.update(changes)
    return OpSpec(**fields)


class FixtureJournal:
    """Explicit single-loop test double for the owner's atomic durable contract."""

    def __init__(self):
        self.rows = {}
        self.completions = []
        self.lost = []
        self.fail_complete = False
        self.changed_at_ms = 0

    async def reserve(self, key, binding, asked=""):
        if key in self.rows:
            previous, reservation = self.rows[key]
            return (
                reservation
                if previous == binding
                else EffectReservation(key, "conflict")
            )
        self.rows[key] = (binding, EffectReservation(key, "pending"))
        return EffectReservation(key, "acquired")

    async def lose(self, reference):
        self.lost.append(reference)

    async def release(self, reference):
        del self.rows[reference]

    async def take_over(self, key, binding):
        return self.rows[key][1]

    async def complete(self, reference, outcome):
        if self.fail_complete:
            raise RuntimeError("fixture completion unavailable")
        binding, current = self.rows[reference]
        if current.state == "completed" and current.outcome != outcome:
            raise RuntimeError("fixture conflicting terminal outcome")
        self.rows[reference] = (
            binding,
            EffectReservation(reference, "completed", outcome),
        )
        self.completions.append(reference)

    async def look(self, key):
        if key not in self.rows:
            return None
        return EffectRow(self.changed_at_ms, self.rows[key][1].outcome)


class FixtureLeases:
    def __init__(self, auto_approve=False):
        self.auto_approve = auto_approve
        self.rows = {}
        self.transitions = 0
        self.replays = Replays()

    def _decided(self, fields):
        return self.auto_approve and fields.get("kind") == "action.approval"

    async def issue(self, **fields):
        # An approval item is decided by a human approver before the plan runs; the
        # double stands for that decision, so a gated plan finds its approval consumed.
        status = ("active", "consumed")[self._decided(fields)]
        self.rows[fields["lease_id"]] = {
            **fields,
            "status": status,
            "revision": 1,
        }
        return {"outcome": "issued"}

    async def get(self, *, tenant, lease_id):
        row = self.rows.get(lease_id)
        return dict(row) if row and row["tenant"] == tenant else None

    async def transition(self, **request):
        return self.replays.answer(
            request,
            lambda: self._moved(
                **{k: v for k, v in request.items() if k != "idempotency_key"}
            ),
        )

    def _moved(self, *, tenant, lease_id, expected_revision, to):
        row = self.rows[lease_id]
        if (
            row["tenant"] != tenant
            or row["revision"] != expected_revision
            or row["status"] != "active"
        ):
            return {"outcome": "conflict"}
        row.update(status=to, revision=row["revision"] + 1, updated_at_ms=1)
        self.transitions += 1
        return {"outcome": "applied"}


def _not_approved(lease):
    if lease and lease["status"] == "revoked":
        return ApprovalRefusal("APPROVAL_DENIED", "approval_denied")
    return ApprovalRefusal("APPROVAL_REQUIRED", "approval_pending")


class FixtureAuthority:
    """The approval check for a test that is not about it: a closed item counts."""

    async def verify(self, lease, **_facts):
        if not lease or lease["status"] != "consumed":
            raise _not_approved(lease)
        return Approved("person:ed", "Ed", "person:ed", 1, False)


class FixtureRuntime:
    service_scopes = frozenset({"example:execute"})
    bindings: dict[str, Any] = {}

    def __init__(self):
        self.calls = []
        self.verifications = 0
        self.on_verify = None
        self.on_acquire = None
        self.on_dispatch = None
        self.subject_allowed = True
        self.subject_calls = []

    async def verify_current(self, supplied):
        self.verifications += 1
        return (
            self.on_verify(supplied, self.verifications) if self.on_verify else supplied
        )

    @asynccontextmanager
    async def as_caller(self, supplied):
        if self.on_acquire:
            self.on_acquire()
        yield object()

    @asynccontextmanager
    async def as_service(self, tenant, *, required_scopes):
        assert required_scopes <= self.service_scopes
        if self.on_acquire:
            self.on_acquire()
        yield object()

    async def check_subject_access(self, supplied, subject):
        self.subject_calls.append((supplied, subject))
        return self.subject_allowed

    async def dispatch(self, op, params, context):
        self.calls.append((op, params, context))
        if self.on_dispatch:
            return await self.on_dispatch()
        return {"value": params["value"]}


class FixtureAudit:
    def __init__(self):
        self.events = []
        self.fail_reserve = False
        self.fail_write = False

    async def reserve(self, event, audit_class, supplied):
        if self.fail_reserve:
            raise RuntimeError("fixture audit unavailable")
        self.events.append(dict(event))
        return "receipt:" + supplied.request_id

    async def write(self, event, audit_class, supplied):
        if self.fail_write:
            raise RuntimeError("fixture outcome unavailable")
        self.events.append(dict(event))


async def engine_gate(_op_id, _tenant):
    """The engine names a single-approver gate for every operation."""
    return {
        "gate_class": "production_qa",
        "approver_roles": ["approvers"],
        "expires_in_ms": 600_000,
    }


def seeded_rules(registry):
    """The rules of a new store: the default ones and one for each operation that plans."""
    kinds = {rule["approvalActionKind"] for _, rule in default_rules("any", registry)}
    kinds |= {op.id for op in registry if op.confirm is not Confirm.NONE}

    async def gate(op_id, tenant):
        return await engine_gate(op_id, tenant) if op_id in kinds else None

    return gate


def only_refusals(audit):
    """No entry, or the entry of an act that never began (ARBORA-OPS-R036.5)."""
    return all(entry["result_status"] == "REFUSED" for entry in audit.events)


def setup_services(op=None, **changes):
    runtime, audit, journal, leases = (
        FixtureRuntime(),
        FixtureAudit(),
        FixtureJournal(),
        FixtureLeases(auto_approve=True),
    )
    registry = changes.pop("registry", None) or Registry([op or operation()])
    fields = dict(
        gate_reader=seeded_rules(registry),
        registry=registry,
        runtime=runtime,
        plans=EgPlanStore(
            SimpleNamespace(control_leases=leases),
            lease_kind="fixture.plan",
            seal_key=b"x" * 32,
            authority=FixtureAuthority(),
        ),
        policy_gate=PolicyGate("none"),
        audit_preflight=audit.reserve,
        audit_write=audit.write,
        effects=journal,
        external_effect_operations=frozenset({(op or operation()).id})
        if changes.get("effects", journal) is not None
        else frozenset(),
    )
    fields.update(changes)
    return (
        InvokeServices(**fields, config=RuntimeConfig()),
        runtime,
        audit,
        journal,
        leases,
    )


def run(
    services,
    *,
    supplied=None,
    params=None,
    op_id="example.write",
    surface=Surface.HTTP,
    **kwargs,
):
    return asyncio.run(
        invoke(
            op_id,
            {} if params is None else params,
            caller() if supplied is None else supplied,
            surface,
            services=services,
            **kwargs,
        )
    )


@pytest.mark.spec("ARBORA-OPS-R009", "ARBORA-OPS-R036")
@pytest.mark.parametrize("surface", list(Surface))
def test_equivalent_surface_authority_and_result(surface):
    services, runtime, audit, _, _ = setup_services()
    result = run(services, surface=surface, idempotency_key="key:one")
    assert result == OpResult(
        value={"value": 1}, details={"audit_ref": audit.events[1]["audit_ref"]}
    )
    assert len(runtime.calls) == 1
    assert runtime.calls[0][2].idempotency_key == "key:one"
    assert audit.events[0]["result_status"] == "PENDING"
    assert audit.events[1]["audit_ref"].startswith("receipt:")
    assert "value" not in audit.events[0]


@pytest.mark.spec("ARBORA-RELEASE-R003.4.18")
def test_a_recorded_success_carries_the_audit_ref_of_its_own_call():
    services, runtime, audit, journal, _ = setup_services()
    first = run(services, idempotency_key="key:ref")
    assert first.code == "OK"
    # The ref is the one the audit entry of this call holds.
    assert first.details["audit_ref"] == audit.events[-1]["audit_ref"]
    assert first.details["audit_ref"].startswith("receipt:")
    # The journal keeps the bare outcome, so a replay is stamped with its own ref.
    ((_, stored),) = journal.rows.values()
    assert "audit_ref" not in stored.outcome.details
    again = run(services, idempotency_key="key:ref")
    assert again.code == "OK" and len(runtime.calls) == 1
    assert again.details["audit_ref"] == audit.events[-1]["audit_ref"]


@pytest.mark.spec("ARBORA-RELEASE-R003.4.18")
def test_a_refusal_never_gains_an_audit_ref_from_the_chokepoint():
    services, _, audit, _, _ = setup_services()
    refused = run(services, params={"extra": 1}, idempotency_key="key:bad")
    assert refused.code == "INVALID_ARGUMENT"
    assert "audit_ref" not in refused.details and audit.events == []


@pytest.mark.parametrize(
    "params",
    [
        {"extra": 1},
        {"tenant": "other"},
        {"payload": {"_actor": "other"}},
        {"payload": {"items": [{"principal": "other"}]}},
        [],
    ],
)
def test_invalid_arguments_precede_authority_and_effect(params):
    services, runtime, audit, _, _ = setup_services()
    assert (
        run(services, params=params, idempotency_key="key").code == "INVALID_ARGUMENT"
    )
    assert not runtime.calls and not audit.events and runtime.verifications == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"authenticated": False},
        {"principal_kind": "robot"},
        {"effective_scopes": frozenset()},
        {"effective_scopes": frozenset({"*"})},
        {"engine_claims": {"principal": "spoof"}},
        {"policy_revision": ""},
    ],
)
def test_invalid_or_insufficient_authority_has_no_effect(changes):
    services, runtime, audit, _, _ = setup_services()
    outcome = run(services, supplied=caller(**changes), idempotency_key="key")
    assert outcome.code in {"UNAUTHENTICATED", "SCOPE_REQUIRED"}
    assert not runtime.calls and only_refusals(audit)


def test_unknown_operation_and_forbidden_surface():
    services, runtime, audit, _, _ = setup_services(
        operation(surfaces=frozenset({Surface.HTTP}))
    )
    assert run(services, op_id="unknown.op").code == "UNKNOWN_OP"
    assert run(services, surface=Surface.MCP).code == "SURFACE_NOT_ALLOWED"
    assert not runtime.calls and only_refusals(audit)


@pytest.mark.parametrize(
    "rule,kind,delegated",
    [
        (PrincipalRule.HUMAN, "service", False),
        (PrincipalRule.HUMAN_UNDELEGATED, "human", True),
        (PrincipalRule.SERVICE_ONLY, "human", False),
    ],
)
def test_policy_disabled_keeps_principal_restrictions(rule, kind, delegated):
    services, runtime, _, _, _ = setup_services(operation(principals=rule))
    result = run(
        services,
        supplied=caller(principal_kind=kind, delegated=delegated),
        idempotency_key="key",
    )
    assert result.code == "PRINCIPAL_NOT_ALLOWED" and not runtime.calls


def test_enabled_pdp_unavailable_is_not_policy_disabled():
    services, runtime, audit, _, _ = setup_services(policy_gate=PolicyGate("remote"))
    assert run(services, idempotency_key="key").code == "POLICY_UNAVAILABLE"
    assert not runtime.calls and only_refusals(audit)


@pytest.mark.parametrize(
    "port", ["runtime", "plans", "policy_gate", "audit_preflight", "audit_write"]
)
def test_missing_required_authority_fails_construction(port):
    with pytest.raises(ValueError, match="authority"):
        setup_services(**{port: None})


def test_provider_schema_requires_authority_and_validation():
    document = catalog(
        (method_row("Fixture", "example:write"),),
        (scope_row("example:write", "domain"),),
    )
    op = operation(params=eg_method_ref("Fixture", "request"))
    registry = Registry([op], catalog=document)
    with pytest.raises(ValueError, match="schema authority"):
        setup_services(op, registry=registry)

    def validate(schema, params):
        if set(params) != {"value"}:
            raise ValueError("extra")
        return params

    services, runtime, _, _, _ = setup_services(
        op, registry=registry, schema_validate=validate
    )
    assert (
        run(services, params={"extra": 1}, idempotency_key="key").code
        == "INVALID_ARGUMENT"
    )
    assert not runtime.calls
    assert run(services, params={"value": 2}, idempotency_key="key").value == {
        "value": 2
    }


def test_native_owner_read_accepts_eg_wire_tenant_after_contract_validation():
    """GetRunWorkItem's required tenant is a checked correlation field."""
    op = operation(
        id="eg.coordination.GetRunWorkItem",
        verb=Verb.ASK,
        params=eg_method_ref("GetRunWorkItem", "request"),
        binding=EgMethod(service="GetRunWorkItem", op="GetRunWorkItem"),
        scopes=frozenset({"work:read"}),
        effect=Effect.READ,
        audit=AuditClass.NONE,
        idempotency=Idempotency.NATURAL,
    )

    def validate(_schema, params):
        assert set(params) == {"tenant", "run_id"}
        return params

    registry = Registry(
        [op],
        catalog=catalog(
            (method_row("GetRunWorkItem", "work:read", domain="coordination"),),
            (scope_row("work:read", "user"),),
        ),
    )
    services, runtime, _audit, _journal, _leases = setup_services(
        op,
        registry=registry,
        schema_validate=validate,
    )

    async def dispatch():
        return {"owner_read": True}

    runtime.on_dispatch = dispatch
    result = run(
        services,
        op_id=op.id,
        supplied=caller(effective_scopes=frozenset({"work:read"})),
        params={"tenant": "tenant:one", "run_id": "run:one"},
    )
    assert result.value == {"owner_read": True}


def test_claims_are_deeply_owned_and_authentication_has_no_default():
    original = {
        "principal": "person:one",
        "tenant": "tenant:one",
        "scopes": ["example:write"],
        "policy_version": "revision:one",
        "delegation": {"chain": ["a"]},
    }
    verified = caller(engine_claims=original, delegated=True)
    original["scopes"].append("example:admin")
    original["delegation"]["chain"].append("b")
    assert verified.engine_claims["scopes"] == ("example:write",)
    assert verified.engine_claims["delegation"]["chain"] == ("a",)
    with pytest.raises(TypeError):
        verified.engine_claims["tenant"] = "changed"
    with pytest.raises(TypeError):
        VerifiedCaller(
            principal="x",
            tenant="y",
            effective_scopes=frozenset(),
            engine_claims={},
            principal_kind="human",
        )
    assert not hasattr(VerifiedCaller, "from_session")


@pytest.mark.parametrize("stage", ["initial", "after_client"])
def test_current_authority_rechecks_block_revocation(stage):
    services, runtime, _, _, _ = setup_services()
    revoked = stage == "initial"

    def verify(supplied, count):
        return replace(supplied, authenticated=False) if revoked else supplied

    def acquire():
        nonlocal revoked
        revoked = True

    runtime.on_verify = verify
    runtime.on_acquire = acquire if stage == "after_client" else None
    assert run(services, idempotency_key="key").code == "UNAUTHENTICATED"
    assert not runtime.calls


def test_verified_refresh_may_not_broaden_or_change_identity():
    services, runtime, _, _, _ = setup_services()
    for changes in (
        {"principal": "other"},
        {"tenant": "other"},
        {"effective_scopes": frozenset({"example:write", "example:admin"})},
    ):
        runtime.on_verify = lambda supplied, count, changes=changes: caller(**changes)
        assert run(services, idempotency_key="key").code == "UNAUTHENTICATED"
    assert not runtime.calls


def test_service_subject_denial_and_caller_owner():
    op = operation(
        executor=Executor.SERVICE,
        executor_scopes=frozenset({"example:execute"}),
        subject=SubjectRef(path="subject"),
    )
    services, runtime, audit, _, _ = setup_services(op)
    runtime.subject_allowed = False
    assert run(services, idempotency_key="key").code == "SUBJECT_ACCESS_DENIED"
    assert not runtime.calls and only_refusals(audit)
    runtime.subject_allowed = True
    assert (
        run(
            services, params={"payload": {"owner_ref": "spoof"}}, idempotency_key="key"
        ).code
        == "INVALID_ARGUMENT"
    )
    assert run(services, idempotency_key="key").code == "OK"
    context = runtime.calls[0][2]
    assert context.owner == caller().principal and context.service_identity
    assert runtime.subject_calls[0][0].principal_kind == "human"
    assert context.owner_ref.startswith("principal:sha256:")


@pytest.mark.spec("ARBORA-A2A-R007", "ARBORA-OPS-R036")
def test_audit_reservation_failure_prevents_dispatch():
    services, runtime, audit, journal, _ = setup_services()
    audit.fail_reserve = True
    assert run(services, idempotency_key="key").code == "UNAVAILABLE"
    assert not runtime.calls and not journal.rows
