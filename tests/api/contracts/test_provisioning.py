"""Fail-closed contracts for AU's Arbora provisioning authority."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import re
from typing import TYPE_CHECKING, Any, cast

import pytest

if TYPE_CHECKING:
    # Only for type hints below (lazy under `from __future__ import
    # annotations`, so this import never actually executes). The no-engine
    # CI job installs no medulla package at all; a module-level
    # runtime import here previously made the WHOLE FILE skip at collection,
    # hiding the several tests below (scope/signature checks) that exercise
    # arbora.api.contracts.provisioning's OWN logic and need no engine package
    # at all. Tests that construct the real generated contract types import
    # them locally instead (see `_binding()` and the tests marked
    # `@pytest.mark.engine` below) so only THOSE genuinely fail closed -- via
    # the real `ModuleNotFoundError` tests/conftest.py's engine-unreachable
    # detection already recognizes -- when the package is absent.
    from medulla.generated.connector_pack import (
        AgentLibraryMutationContext,
        McpCatalogSnapshotBinding,
    )


from arbora.access.action_policy import (
    ActionDecision,
    ActionPolicies,
    ActionRequest,
    PolicyDisposition,
    PolicyReceipt,
)
from arbora.api.contracts.provisioning import (
    PackImportAuthorityResolver,
    ProvisioningAuthorityError,
    pack_import_authority,
)
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.session import (
    GraphSession,
    ScopeError,
    use_session,
)

# No file-level `engine` mark: test_resolver_requires_pack_control_scope_before_providers
# and test_resolver_does_not_accept_a_caller_supplied_policy below exercise
# arbora.api.contracts.provisioning's own scope/signature logic and construct
# no generated medulla contract at all. Every OTHER test here calls
# the resolver (which imports the generated contract unconditionally at the
# very top of its own body) and is marked `@pytest.mark.engine` individually.


def _session(
    *, scopes: frozenset[str] = frozenset({"agent:pack-control"})
) -> GraphSession:
    actor = ActorContext(
        actor_id="service:arbora",
        actor_type=ActorType.AUTOMATED_SERVICE,
        tenant_id="tenant-a",
        authenticated=True,
        used_by=SessionUse.REQUEST,
    )
    return GraphSession(
        actor=actor,
        tenant="tenant-a",
        scopes=scopes,
        graph="tenant-a",
        audience="arbora",
        policy_version="policy-a",
    )


class _Policy:
    def __init__(self, *, allow: bool) -> None:
        self.allow = allow
        self.requests: list[ActionRequest] = []

    def decide(self, request: ActionRequest) -> ActionDecision:
        self.requests.append(request)
        receipt = PolicyReceipt(
            receipt_id="action_decision:test",
            request_digest=request.digest(),
            disposition=(
                PolicyDisposition.APPROVE if self.allow else PolicyDisposition.DENY
            ),
            policy_origin="test",
        )
        return ActionDecision(
            decision="allow" if self.allow else "deny",
            tier="auto" if self.allow else "forbidden",
            request=request,
            receipt=receipt,
        )


class _AllowWithoutReceipt:
    def decide(self, request: ActionRequest) -> ActionDecision:
        return ActionDecision(decision="allow", tier="auto", request=request)


def _install_policy(monkeypatch: pytest.MonkeyPatch, policy: Any) -> None:
    monkeypatch.setattr(
        ActionPolicies, "for_engine", lambda _self, _engine=None: policy
    )


def _binding() -> Any:
    from medulla.generated.connector_pack import McpCatalogSnapshotBinding

    digest = "ab" * 32
    return McpCatalogSnapshotBinding(
        authorization_scope_digest=digest,
        catalog_generation=3,
        child_connection_generation=4,
        configuration_revision=7,
        snapshot_digest=digest,
    )


def _resolve_pack_import(
    resolver: PackImportAuthorityResolver,
) -> tuple[McpCatalogSnapshotBinding, AgentLibraryMutationContext]:
    async def await_resolver() -> tuple[
        McpCatalogSnapshotBinding, AgentLibraryMutationContext
    ]:
        return await resolver("mcp-main")

    return asyncio.run(await_resolver())


def _assert_policy_refuses_before_binding_load(
    monkeypatch: pytest.MonkeyPatch, policy: Any
) -> None:
    session = _session()
    binding_loaded = False
    _install_policy(monkeypatch, policy)

    def binding() -> Any:
        nonlocal binding_loaded
        binding_loaded = True
        return _binding()

    with use_session(session):
        resolver = pack_import_authority(
            object(),
            session,
            action_policies=ActionPolicies(),
            catalog_binding=binding,
            serving_principal=lambda: "principal:sha256:" + ("ab" * 32),
        )
        with pytest.raises(ProvisioningAuthorityError, match="not authorized"):
            _resolve_pack_import(resolver)
    assert not binding_loaded


@pytest.mark.engine
def test_policy_issued_resolver_returns_generated_contracts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    binding = _binding()
    owner = "principal:sha256:" + ("cd" * 32)
    session = _session()
    policy = _Policy(allow=True)
    _install_policy(monkeypatch, policy)
    with use_session(session):
        resolver = pack_import_authority(
            object(),
            session,
            action_policies=ActionPolicies(),
            catalog_binding=lambda: binding,
            serving_principal=lambda: owner,
        )
        actual_binding, context = _resolve_pack_import(resolver)

    assert actual_binding is binding
    assert context.principal == owner
    assert context.tenant_id == "tenant-a"
    assert context.purpose_id == "connector-pack:import"
    assert context.actor_scope == context.caller_principal
    assert context.caller_principal == (
        "principal:sha256:" + hashlib.sha256(b"service:arbora").hexdigest()
    )
    assert re.fullmatch(r"[0-9a-f]{64}", context.attempt_nonce)
    assert context.policy_decision_id == "action_decision:test"
    assert policy.requests[0].kind == "connector_pack_import"
    assert policy.requests[0].target == "mcp-main"


def test_resolver_requires_pack_control_scope_before_providers() -> None:
    session = _session(scopes=frozenset())
    called = False

    def binding() -> Any:
        nonlocal called
        called = True
        return _binding()

    with use_session(session), pytest.raises(ScopeError):
        pack_import_authority(
            object(),
            session,
            action_policies=ActionPolicies(),
            catalog_binding=binding,
            serving_principal=lambda: "principal:sha256:" + ("ab" * 32),
        )
    assert not called


def test_resolver_does_not_accept_a_caller_supplied_policy() -> None:
    assert "policy" not in inspect.signature(pack_import_authority).parameters


@pytest.mark.engine
def test_resolver_refuses_without_effect_authorizing_policy_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Also needs the engine package: ``resolve()`` imports the generated
    contract unconditionally before it even reaches the policy check this
    test targets (see ``meristem/api/provisioning.py``), so a denied
    policy is unreachable here without it."""
    _assert_policy_refuses_before_binding_load(monkeypatch, _Policy(allow=False))


@pytest.mark.engine
def test_resolver_refuses_an_allow_decision_without_a_policy_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _assert_policy_refuses_before_binding_load(monkeypatch, _AllowWithoutReceipt())


@pytest.mark.engine
def test_resolver_refuses_malformed_authoritative_principal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _session()
    _install_policy(monkeypatch, _Policy(allow=True))
    with use_session(session):
        resolver = pack_import_authority(
            object(),
            session,
            action_policies=ActionPolicies(),
            catalog_binding=lambda: _binding(),
            serving_principal=lambda: "service:arbora",
        )
        with pytest.raises(ProvisioningAuthorityError, match="opaque"):
            _resolve_pack_import(resolver)


@pytest.mark.engine
def test_resolver_refuses_a_non_generated_binding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from medulla.generated.connector_pack import McpCatalogSnapshotBinding

    session = _session()
    _install_policy(monkeypatch, _Policy(allow=True))
    with use_session(session):
        resolver = pack_import_authority(
            object(),
            session,
            action_policies=ActionPolicies(),
            catalog_binding=lambda: cast(McpCatalogSnapshotBinding, object()),
            serving_principal=lambda: "principal:sha256:" + ("ab" * 32),
        )
        with pytest.raises(ProvisioningAuthorityError, match="generated"):
            _resolve_pack_import(resolver)
