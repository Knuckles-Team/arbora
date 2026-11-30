"""Focused authority tests for the operational-admin store (ARBORA-OPS-R024.5).

Covers ops.doctor, ops.config, ops.tenants, ops.backup, and ops.restore: all
bound to one typed port, scoped to the caller's own tenant, failing closed
with UNAVAILABLE when the port is not composed, matching the
memory-store convention (ARBORA-OPS-R024.4).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import ops as ops_admin
from arbora.api.ops.ops import (
    BackupReceipt,
    DoctorReport,
    OperationalConfig,
    RestoreReceipt,
    TenantPage,
)
from arbora.core.settings import RuntimeConfig
from tests.question_kinds import declare_question_kinds

_OPS = {op.id: op for op in ops_admin.operations()}


def _context(
    *,
    store: object | None,
    idempotency_key: str | None = "idem-1",
    tenant: str = "tenant-a",
):
    caller = SimpleNamespace(tenant=tenant, principal="caller-a")
    services: dict[str, object] = {"config": RuntimeConfig()}
    if store is not None:
        services["ops_admin_store"] = store
    return SimpleNamespace(
        caller=caller, services=services, idempotency_key=idempotency_key
    )


class _FakeOpsAdminStore:
    def __init__(self) -> None:
        self.doctor_calls: list[str] = []
        self.config_calls: list[str] = []
        self.tenants_calls: list[tuple[str, str | None, int]] = []
        self.backup_calls: list[tuple[str, str, str]] = []
        self.restore_calls: list[tuple[str, str, str]] = []

    async def doctor(self, *, tenant: str) -> DoctorReport:
        self.doctor_calls.append(tenant)
        return DoctorReport(tenant=tenant, status="healthy", checks={"disk": "ok"})

    async def get_config(self, *, tenant: str) -> OperationalConfig:
        self.config_calls.append(tenant)
        return OperationalConfig(tenant=tenant, settings={"retention_days": 30})

    async def list_tenants(
        self, *, tenant: str, cursor: str | None, limit: int
    ) -> TenantPage:
        self.tenants_calls.append((tenant, cursor, limit))
        return TenantPage(tenants=(tenant,), next_cursor=None)

    async def backup(
        self, *, tenant: str, label: str, idempotency_key: str
    ) -> BackupReceipt:
        self.backup_calls.append((tenant, label, idempotency_key))
        return BackupReceipt(tenant=tenant, backup_id="backup-1", status="reserved")

    async def restore(
        self, *, tenant: str, backup_id: str, idempotency_key: str
    ) -> RestoreReceipt:
        self.restore_calls.append((tenant, backup_id, idempotency_key))
        return RestoreReceipt(tenant=tenant, backup_id=backup_id, status="reserved")


async def test_ops_doctor_is_scoped_to_the_callers_own_tenant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    declare_question_kinds(
        monkeypatch, "autonomy_verdict", "tool_relevance", "team_coordination"
    )
    store = _FakeOpsAdminStore()
    context = _context(store=store, tenant="tenant-a")
    result = await ops_admin.handle_ops_doctor(context, {}, _OPS["ops.doctor"])
    checks = result["value"]["checks"]
    assert checks.pop("operator_audit").startswith("operator_audit: ")
    assert result == {
        "value": {"tenant": "tenant-a", "status": "healthy", "checks": {"disk": "ok"}}
    }
    assert store.doctor_calls == ["tenant-a"]


async def test_ops_doctor_fails_closed_when_store_not_composed() -> None:
    context = _context(store=None)
    with pytest.raises(OperationRefused) as excinfo:
        await ops_admin.handle_ops_doctor(context, {}, _OPS["ops.doctor"])
    assert excinfo.value.code == "UNAVAILABLE"


async def test_ops_config_is_scoped_to_the_callers_own_tenant() -> None:
    store = _FakeOpsAdminStore()
    context = _context(store=store, tenant="tenant-b")
    result = await ops_admin.handle_ops_config(context, {}, _OPS["ops.config"])
    assert result == {
        "value": {"tenant": "tenant-b", "settings": {"retention_days": 30}}
    }
    assert store.config_calls == ["tenant-b"]


async def test_ops_config_fails_closed_when_store_not_composed() -> None:
    context = _context(store=None)
    with pytest.raises(OperationRefused) as excinfo:
        await ops_admin.handle_ops_config(context, {}, _OPS["ops.config"])
    assert excinfo.value.code == "UNAVAILABLE"


async def test_ops_tenants_is_scoped_to_the_callers_own_tenant() -> None:
    store = _FakeOpsAdminStore()
    context = _context(store=store, tenant="tenant-a")
    result = await ops_admin.handle_ops_tenants(
        context, {"cursor": None, "limit": 25}, _OPS["ops.tenants"]
    )
    assert result == {"value": {"tenants": ["tenant-a"], "next_cursor": None}}
    assert store.tenants_calls == [("tenant-a", None, 25)]


async def test_ops_tenants_fails_closed_when_store_not_composed() -> None:
    context = _context(store=None)
    with pytest.raises(OperationRefused) as excinfo:
        await ops_admin.handle_ops_tenants(
            context, {"cursor": None, "limit": 25}, _OPS["ops.tenants"]
        )
    assert excinfo.value.code == "UNAVAILABLE"


async def test_ops_backup_is_scoped_to_the_callers_own_tenant() -> None:
    store = _FakeOpsAdminStore()
    context = _context(store=store, tenant="tenant-b")
    result = await ops_admin.handle_ops_backup(
        context, {"label": "nightly"}, _OPS["ops.backup"]
    )
    assert result == {
        "value": {"tenant": "tenant-b", "backup_id": "backup-1", "status": "reserved"}
    }
    assert store.backup_calls == [("tenant-b", "nightly", "idem-1")]


async def test_ops_backup_fails_closed_when_store_not_composed() -> None:
    context = _context(store=None)
    with pytest.raises(OperationRefused) as excinfo:
        await ops_admin.handle_ops_backup(
            context, {"label": "nightly"}, _OPS["ops.backup"]
        )
    assert excinfo.value.code == "UNAVAILABLE"


async def test_ops_backup_requires_an_idempotency_key() -> None:
    context = _context(store=_FakeOpsAdminStore(), idempotency_key=None)
    with pytest.raises(ValueError, match="Idempotency-Key"):
        await ops_admin.handle_ops_backup(
            context, {"label": "nightly"}, _OPS["ops.backup"]
        )


async def test_ops_restore_is_scoped_to_the_callers_own_tenant() -> None:
    store = _FakeOpsAdminStore()
    context = _context(store=store, tenant="tenant-b")
    result = await ops_admin.handle_ops_restore(
        context, {"backup_id": "backup-1"}, _OPS["ops.restore"]
    )
    assert result == {
        "value": {"tenant": "tenant-b", "backup_id": "backup-1", "status": "reserved"}
    }
    assert store.restore_calls == [("tenant-b", "backup-1", "idem-1")]


async def test_ops_restore_fails_closed_when_store_not_composed() -> None:
    context = _context(store=None)
    with pytest.raises(OperationRefused) as excinfo:
        await ops_admin.handle_ops_restore(
            context, {"backup_id": "backup-1"}, _OPS["ops.restore"]
        )
    assert excinfo.value.code == "UNAVAILABLE"


async def test_ops_restore_requires_an_idempotency_key() -> None:
    context = _context(store=_FakeOpsAdminStore(), idempotency_key=None)
    with pytest.raises(ValueError, match="Idempotency-Key"):
        await ops_admin.handle_ops_restore(
            context, {"backup_id": "backup-1"}, _OPS["ops.restore"]
        )


def test_ops_admin_operations_declare_distinct_read_and_admin_scopes() -> None:
    operations = {op.id: op for op in ops_admin.operations()}
    assert operations["ops.doctor"].scopes == frozenset({"ops:read"})
    assert operations["ops.config"].scopes == frozenset({"ops:read"})
    assert operations["ops.tenants"].scopes == frozenset({"ops:read"})
    backup_op = operations["ops.backup"]
    restore_op = operations["ops.restore"]
    assert backup_op.scopes == frozenset({"ops:admin"})
    assert backup_op.effect.value == "admin"
    assert backup_op.idempotency.value == "key_required"
    assert restore_op.scopes == frozenset({"ops:admin"})
    assert restore_op.effect.value == "admin"
    assert restore_op.idempotency.value == "key_required"


@pytest.mark.spec("ARBORA-OPS-R024")
@pytest.mark.spec("ARBORA-OPS-R024.5")
def test_backup_restore_require_step_up_and_audit() -> None:
    import time

    from test_invoke_contract import caller, run, setup_services

    from arbora.api.registry import Surface

    for op_id in ("ops.backup", "ops.restore"):
        op = _OPS[op_id]
        params = (
            {"backup_id": "backup-1"}
            if op_id == "ops.restore"
            else {"label": "nightly"}
        )
        services, runtime, audit, _, _ = setup_services(op)

        async def _effect():
            return {"value": {"tenant": "tenant:one"}}

        runtime.on_dispatch = _effect
        scope = frozenset({"ops:admin"})
        fresh = caller(effective_scopes=scope, mfa_at_ms=int(time.time() * 1000))
        plain = caller(effective_scopes=scope)
        preview = run(
            services,
            op_id=op_id,
            params=params,
            supplied=plain,
            idempotency_key="k1",
        )
        reference = preview.details["plan_ref"]
        # A plain confirmation (no fresh MFA) cannot complete the admin effect.
        refused = run(
            services,
            op_id=op_id,
            params=params,
            supplied=plain,
            surface=Surface.CONSOLE,
            plan_ref=reference,
            idempotency_key="k1",
        )
        assert refused.code == "PRINCIPAL_NOT_ALLOWED"
        assert not runtime.calls and not audit.events
        done = run(
            services,
            op_id=op_id,
            params=params,
            supplied=fresh,
            surface=Surface.CONSOLE,
            plan_ref=reference,
            idempotency_key="k1",
        )
        assert done.code == "OK", done
        assert len(runtime.calls) == 1
        assert [e["result_status"] for e in audit.events][0] == "PENDING"
        assert len(audit.events) == 2


def _evidence(**over):
    evidence = {
        "evidence_run_id": "run-1",
        "observed_at_ms": 9_000,
        "last_progress_ms": 1_000,
        "cpu_time_ms": 5,
        "output_bytes": 0,
        "holds_child_output": False,
    }
    return {**evidence, **over}


def _process_params(**over):
    return {
        "run_id": "run-1",
        "process_id": "proc-1",
        "evidence": _evidence(),
        **over,
    }


class _Terminator:
    def __init__(self) -> None:
        self.stopped: list[dict] = []

    async def terminate(self, **kwargs) -> None:
        self.stopped.append(kwargs)


def _decided(monkeypatch, option):
    from tests.api._question_support import answered, served

    return served(monkeypatch, decide=lambda _p: answered(option))


@pytest.mark.spec("ARBORA-OPS-R055.1")
async def test_process_proposal_is_proposal_only(monkeypatch) -> None:
    terminator = _Terminator()
    for verdict in ("zombie", "hung", "progressing"):
        ctx, engine = _decided(monkeypatch, verdict)
        ctx.services["process_terminator"] = terminator
        answer = await ops_admin.handle_process_propose(
            ctx, _process_params(), _OPS["ops.process.propose"]
        )
        proposal = answer["value"]
        assert proposal["verdict"] == verdict
        assert proposal["evidence_digest"] == ops_admin.liveness_digest(
            _process_params()
        )
        question = engine.sent[0][1]["request"]
        assert question["question"]["kind"] == "process_remediation"
    # A proposal stops nothing.
    assert terminator.stopped == []
    assert _OPS["ops.process.propose"].scopes == frozenset({"ops:read"})


@pytest.mark.spec("ARBORA-OPS-R055.1")
async def test_process_proposal_passes_engine_evidence_refusals_through(
    monkeypatch,
) -> None:
    from medulla import EngineResponseError

    from tests.api._question_support import served

    for code in ("LIVENESS_EVIDENCE_STALE", "LIVENESS_EVIDENCE_MISMATCH"):
        ctx, _ = served(
            monkeypatch, decide=EngineResponseError("INVALID_REQUEST", f"{code}: x")
        )
        with pytest.raises(OperationRefused) as refused:
            await ops_admin.handle_process_propose(
                ctx, _process_params(), _OPS["ops.process.propose"]
            )
        assert refused.value.details["engine_code"] == code


@pytest.mark.spec("ARBORA-OPS-R055")
@pytest.mark.spec("ARBORA-OPS-R055.2")
async def test_process_remediation_requires_run_bound_approval(monkeypatch) -> None:
    op = _OPS["ops.process.terminate"]
    assert op.scopes == frozenset({"ops:admin"}) and op.effect.value == "admin"
    assert op.confirm is not None
    assert op.confirm.value == "plan"
    digest = ops_admin.liveness_digest(_process_params())
    params = _process_params(evidence_digest=digest)
    terminator = _Terminator()
    ctx, _engine = _decided(monkeypatch, "zombie")
    ctx.services["process_terminator"] = terminator
    answer = await ops_admin.handle_process_terminate(ctx, params, op)
    assert answer["value"]["terminated"] is True
    assert terminator.stopped == [
        {"run_id": "run-1", "process_id": "proc-1", "approval_ref": digest}
    ]
    # Evidence that no longer matches the approved digest applies nothing.
    drifted = {**params, "evidence": _evidence(last_progress_ms=8_999)}
    with pytest.raises(OperationRefused) as mismatch:
        await ops_admin.handle_process_terminate(ctx, drifted, op)
    assert mismatch.value.code == "POLICY_DENIED"
    # A process the engine finds progressing is not stopped.
    live, _ = _decided(monkeypatch, "progressing")
    live.services["process_terminator"] = terminator
    with pytest.raises(OperationRefused) as progressing:
        await ops_admin.handle_process_terminate(live, params, op)
    assert progressing.value.code == "POLICY_DENIED"
    # No composed terminator is UNAVAILABLE before any engine call.
    bare, engine = _decided(monkeypatch, "zombie")
    with pytest.raises(OperationRefused) as unbound:
        await ops_admin.handle_process_terminate(bare, params, op)
    assert unbound.value.code == "UNAVAILABLE" and engine.sent == []
    assert len(terminator.stopped) == 1
