"""Focused authority tests for the operational-admin store (ARBORA-OPS-R024.5).

Covers ops.doctor, ops.config, ops.tenants, ops.backup, and ops.restore: all
the checks and the settings come from one typed port, and a backup and a restore are
engine calls under the caller's own claims.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from arbora.api.errors import to_envelope
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import ops as ops_admin
from arbora.api.ops.ops import (
    DoctorReport,
    OperationalConfig,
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

    async def doctor(self, *, tenant: str) -> DoctorReport:
        self.doctor_calls.append(tenant)
        return DoctorReport(tenant=tenant, status="healthy", checks={"disk": "ok"})

    async def get_config(self, *, tenant: str) -> OperationalConfig:
        self.config_calls.append(tenant)
        return OperationalConfig(tenant=tenant, settings={"retention_days": 30})


async def test_ops_doctor_is_scoped_to_the_callers_own_tenant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    declare_question_kinds(
        monkeypatch, "autonomy_verdict", "tool_relevance", "team_coordination"
    )
    store = _FakeOpsAdminStore()
    context = _context(store=store, tenant="tenant-a")
    result = await ops_admin.handle_ops_doctor(context, {}, _OPS["ops.doctor"])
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


async def test_ops_tenants_names_the_tenant_of_the_session() -> None:
    result = await ops_admin.handle_ops_tenants(
        _context(store=None, tenant="tenant-a"), {"limit": 25}, _OPS["ops.tenants"]
    )
    assert result == {"value": {"tenants": ["tenant-a"], "next_cursor": None}}


@pytest.fixture
def engine_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    sent: list[tuple[str, dict]] = []

    async def send(context, method, params, *, scope, idempotent=False):
        assert scope == "admin:backup"
        sent.append((method, params))
        return {"shards": 4}

    async def send_as_caller(context, method, params, *, idempotent=False):
        sent.append((f"{method} as the caller", params))
        return {"shards": 4}

    monkeypatch.setattr(ops_admin, "engine_send_as_process", send)
    monkeypatch.setattr(ops_admin, "engine_send", send_as_caller)
    return sent


@pytest.mark.spec("ARBORA-OPS-R024.5")
async def test_a_backup_gets_one_new_name_for_each_confirmed_call(engine_calls) -> None:
    async def backup(**over):
        answer = await ops_admin.handle_ops_backup(
            _context(store=None, **over), {"label": "nightly"}, _OPS["ops.backup"]
        )
        return answer["value"]

    first, repeated = await backup(), await backup()
    assert first == repeated and first["status"] == "done"
    assert first["report"] == {"shards": 4}
    others = [await backup(tenant="tenant-b"), await backup(idempotency_key="idem-2")]
    assert len({first["backup_id"], *(o["backup_id"] for o in others)}) == 3
    # The name is a plain name for the engine's own backup folder, never a path.
    assert engine_calls[0] == (
        "Backup",
        {"destination": first["backup_id"], "label": "nightly"},
    )
    assert first["backup_id"].replace("-", "").isalnum()
    with pytest.raises(ValueError, match="Idempotency-Key"):
        await backup(idempotency_key=None)
    with pytest.raises(ValueError, match="destination"):
        ops_admin.OpsBackupParams.model_validate(
            {"label": "nightly", "destination": "/srv/other"}
        )


@pytest.mark.spec("ARBORA-OPS-R024.5")
async def test_an_engine_without_a_backup_folder_says_what_is_missing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def refuse(context, method, params, *, scope, idempotent=False):
        raise ops_admin.EngineRefusal("ENGINE_UNAVAILABLE")

    monkeypatch.setattr(ops_admin, "engine_send_as_process", refuse)
    with pytest.raises(OperationRefused) as refused:
        await ops_admin.handle_ops_backup(
            _context(store=None), {"label": "nightly"}, _OPS["ops.backup"]
        )
    names = {"op": "ops.backup", "request_id": "r", "registry_digest": "g"}
    told = to_envelope(refused.value, **names)[1]["error"]
    assert (told["code"], told["details"]["reason"]) == (
        "UNAVAILABLE",
        "engine_backup_folder_not_usable",
    )
    assert "MEDULLA_BACKUP_ROOT" in caplog.text


@pytest.mark.spec("ARBORA-OPS-R024.5")
async def test_a_restore_prepares_a_copy_and_takes_no_path(engine_calls) -> None:
    params = {"backup_id": "backup-1", "target_shards": 4}
    answer = await ops_admin.handle_ops_restore(
        _context(store=None), params, _OPS["ops.restore"]
    )
    assert answer["value"]["status"] == "prepared"
    sent = {"source": "backup-1", "target_shards": 4}
    assert engine_calls == [("Restore as the caller", sent)]
    for name in ("../other", "/srv/store", "", ".hidden"):
        with pytest.raises(ValueError):
            ops_admin.OpsRestoreParams(backup_id=name, target_shards=4)


def test_ops_admin_operations_declare_distinct_read_and_admin_scopes() -> None:
    operations = {op.id: op for op in ops_admin.operations()}
    assert operations["ops.doctor"].scopes == frozenset({"ops:read"})
    assert operations["ops.config"].scopes == frozenset({"ops:read"})
    assert operations["ops.tenants"].scopes == frozenset({"ops:read"})
    backup_op = operations["ops.backup"]
    restore_op = operations["ops.restore"]
    assert backup_op.scopes == frozenset({"admin:backup"})
    assert backup_op.effect.value == "admin"
    assert backup_op.idempotency.value == "key_required"
    assert restore_op.scopes == frozenset({"admin:backup"})
    assert restore_op.effect.value == "admin"
    assert restore_op.idempotency.value == "key_required"


@pytest.mark.spec("ARBORA-OPS-R024")
@pytest.mark.spec("ARBORA-OPS-R024.5")
def test_backup_restore_require_step_up_and_audit() -> None:
    import time

    from test_invoke_contract import caller, only_refusals, run, setup_services

    from arbora.api.registry import Surface

    for op_id in ("ops.backup", "ops.restore"):
        op = _OPS[op_id]
        params = (
            {"backup_id": "backup-1", "target_shards": 4}
            if op_id == "ops.restore"
            else {"label": "nightly"}
        )
        services, runtime, audit, _, _ = setup_services(op)

        async def _effect():
            return {"value": {"tenant": "tenant:one"}}

        runtime.on_dispatch = _effect
        scope = frozenset({"admin:backup"})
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
        assert not runtime.calls and only_refusals(audit)
        audit.events.clear()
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
    assert op.confirm.value == "console"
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
