"""Focused authority tests for access operation handlers."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from arbora.api.ops import access_service as service
from arbora.security.elevation import ElevationStatus
from tests.api._engine_double import patch_engine_send


def _context(*, principal: str = "approver", delegated: bool = False):
    caller = SimpleNamespace(
        principal=principal,
        tenant="tenant-a",
        delegated=delegated,
        effective_scopes=frozenset({"rbac:approve-elevation"}),
        engine_claims={"agent_id": principal, "tenant": "tenant-a"},
    )
    leases = SimpleNamespace(get=AsyncMock(), list=AsyncMock(), transition=AsyncMock())
    return SimpleNamespace(caller=caller, client=SimpleNamespace(control_leases=leases))


async def test_action_approval_decision_uses_verified_tenant_and_revision() -> None:
    context = _context()
    lease = {"kind": service.ACTION_APPROVAL_KIND, "status": "active", "revision": 7}
    context.client.control_leases.get.return_value = lease
    context.client.control_leases.transition.return_value = {"outcome": "applied"}
    result = await service.grant_approval(
        context, {"approval_id": "action_approval:7"}, None
    )
    assert result == {"outcome": "applied"}
    context.client.control_leases.transition.assert_awaited_once_with(
        tenant="tenant-a",
        lease_id="action_approval:7",
        expected_revision=7,
        to="consumed",
        idempotency_key="decide:action_approval:7",
    )


async def test_action_approval_refuses_wrong_kind_before_transition() -> None:
    context = _context()
    context.client.control_leases.get.return_value = {
        "kind": "capacity.lease",
        "status": "active",
        "revision": 2,
    }
    with pytest.raises(LookupError):
        await service.deny_approval(context, {"approval_id": "action_approval:7"}, None)
    context.client.control_leases.transition.assert_not_awaited()


async def test_elevation_deny_does_not_disguise_revoke() -> None:
    with pytest.raises(NotImplementedError, match="ELEVATION_DENY_UNAVAILABLE"):
        await service.deny_elevation(_context(), {"elevation_id": "e"}, None)


async def test_lease_listing_uses_verified_tenant() -> None:
    context = _context()
    context.client.control_leases.list.return_value = {
        "leases": [],
        "next_cursor": None,
    }
    await service.list_leases(context, {"kind": "action.approval"}, None)
    context.client.control_leases.list.assert_awaited_once_with(
        tenant="tenant-a", kind="action.approval", status=None, cursor=None, limit=100
    )


def test_operations_require_console_confirmation_for_decisions() -> None:
    pytest.importorskip("arbora.api.registry")
    from arbora.api.ops.access import operations

    ops = {op.id: op for op in operations()}
    assert "access.elevation.deny" not in ops
    # approvals.* stay unregistered until EG publishes approvals:read/decide
    # (ARBORA-IDENTITY-R019 follow-up); service.py still implements them.
    assert "approvals.grant" not in ops
    assert "approvals.deny" not in ops
    op = ops["access.elevation.approve"]
    assert op.confirm is not None
    assert op.confirm.value == "console"
    assert op.principals.value == "human_undelegated"


@pytest.mark.spec("ARBORA-IDENTITY-R001.1")
def test_generated_schema_types_elevation_params_result_receipt_and_refusals() -> None:
    from arbora.api.errors import ArboraErrorCode
    from arbora.api.ops.access import operations

    ops = {op.id: op for op in operations()}
    request = ops["access.elevation.request"].params.model_json_schema()
    assert set(request["properties"]) == {
        "scopes",
        "span_ms",
        "justification",
        "elevation_id",
    }
    assert request["required"] == ["scopes", "span_ms", "justification"]
    assert request["properties"]["scopes"]["maxItems"] == 16
    assert request["properties"]["justification"]["maxLength"] == 2048
    assert "path" not in request["properties"]
    approve = ops["access.elevation.approve"].params.model_json_schema()
    assert set(approve["properties"]) == {"elevation_id", "request_digest"}
    assert set(
        ops["access.elevation.revoke"].params.model_json_schema()["properties"]
    ) == {"elevation_id"}
    assert not ops["access.elevation.list"].params.model_json_schema()["properties"]
    for name in ("request", "approve", "revoke"):
        result = ops[f"access.elevation.{name}"].result.model_json_schema()
        assert {"elevation_id", "request_digest", "remaining_ms", "own"} <= set(
            result["properties"]
        )
        assert "receipt" in result["required"]
    listing = ops["access.elevation.list"].result.model_json_schema()
    assert set(listing["properties"]) == {"elevations"}
    for code in (
        "ELEVATION_STALE_VIEW",
        "ELEVATION_APPROVAL_SURFACE",
        "ELEVATION_APPROVER_DELEGATED",
        "ELEVATION_APPROVER_SCOPE",
    ):
        assert ArboraErrorCode(code)


@pytest.mark.spec("ARBORA-IDENTITY-R001.1")
async def test_elevation_write_returns_the_view_with_a_receipt(monkeypatch) -> None:
    from arbora.security.elevation import ElevationScope, ElevationView

    view = ElevationView(
        elevation_id="e1",
        grantee="alice",
        status=ElevationStatus.REQUESTED,
        scopes=[ElevationScope(graph="g", action="read")],
        span_ms=1000,
        justification="why",
        request_digest="d" * 8,
        requested_at_ms=1,
        revision=1,
    )
    fake = SimpleNamespace(request=AsyncMock(return_value=view))
    monkeypatch.setattr(service, "_elevations", lambda _context: fake)
    context = _context()
    context.audit_ref = '["ref", 3]'
    result = await service.request_elevation(
        context,
        {
            "scopes": [{"graph": "g", "action": "read"}],
            "span_ms": 1000,
            "justification": "why",
        },
        None,
    )
    assert result["receipt"] == {"audit_ref": '["ref", 3]', "request_digest": "d" * 8}
    assert result["elevation_id"] == "e1"


@pytest.mark.spec("ARBORA-IDENTITY-R001.1")
async def test_surface_refusal_keeps_its_stable_code(monkeypatch) -> None:
    from arbora.api.invoke.pipeline import OperationRefused
    from arbora.security.elevation import ElevationRefused

    fake = SimpleNamespace(
        approve=AsyncMock(side_effect=ElevationRefused("ELEVATION_STALE_VIEW", "x"))
    )
    monkeypatch.setattr(service, "_elevations", lambda _context: fake)
    context = _context()
    context.caller.engine_claims = {"agent_id": "approver"}
    with pytest.raises(OperationRefused) as raised:
        await service.approve_elevation(
            context, {"elevation_id": "e1", "request_digest": "d"}, None
        )
    assert raised.value.code == "ELEVATION_STALE_VIEW"


class _Engine:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []

    async def send_main(self, context, method, params, **kwargs):
        self.sent.append((method, params))
        return {"ok": True}


@pytest.mark.spec("ARBORA-IDENTITY-R651")
async def test_a_share_says_who_reads_the_node(monkeypatch) -> None:
    from arbora.api.ops import access

    said = "share_granted: only the owner and the named readers read the node"

    async def answer(*_args, **_kwargs) -> str:
        return said

    patch_engine_send(monkeypatch, answer)
    grant = {"node_id": "n1", "scope": "tenant", "grantees": ["person:bob"]}
    told = await access.grant_share(_context(), grant, None)
    assert told == {"value": {"result": said}}
    op = next(op for op in access.operations() if op.id == "access.share.grant")
    assert "named readers only" in op.summary
    field = access.ShareParams.model_fields["grantees"]
    assert "only readers beside the owner" in (field.description or "")


@pytest.mark.spec("ARBORA-IDENTITY-R651")
async def test_share_grant_and_revoke_reach_engine(monkeypatch) -> None:
    from arbora.api.ops import access

    engine = _Engine()
    patch_engine_send(monkeypatch, engine.send_main)
    context = _context()
    grant = {"node_id": "n1", "scope": "tenant", "grantees": ["person:bob"]}
    await access.grant_share(context, grant, None)
    await access.revoke_share(context, {"node_id": "n1"}, None)
    assert engine.sent == [
        ("RbacAdmin", {"op": {"ShareGrant": grant}}),
        ("RbacAdmin", {"op": {"ShareRevoke": {"node_id": "n1"}}}),
    ]
    ops = {op.id: op for op in access.operations()}
    assert ops["access.share.grant"].scopes == frozenset({"access:share"})
    assert ops["access.share.revoke"].scopes == frozenset({"access:share"})


@pytest.mark.spec("ARBORA-IDENTITY-R652")
async def test_ownership_apply_requires_approval(monkeypatch) -> None:
    from arbora.api.ops import access
    from arbora.api.registry import Confirm

    engine = _Engine()
    patch_engine_send(monkeypatch, engine.send_main)
    context = _context()
    await access.plan_ownership(context, {"graph": "g1"}, None)
    apply = {"graph": "g1", "plan": [], "plan_digest": "d", "signals_digest": "s"}
    await access.apply_ownership(context, apply, None)
    assert engine.sent[0] == ("GraphOwnershipPlan", {"graph": "g1"})
    assert engine.sent[1] == ("RbacAdmin", {"op": {"ApplyOwnership": apply}})
    ops = {op.id: op for op in access.operations()}
    assert ops["access.ownership.plan"].scopes == frozenset({"access:ownership"})
    assert (
        ops["access.ownership.apply"].confirm is Confirm.PLAN
    )  # the approval is the plan
