"""The approval reference reaches every connector call path (ARBORA-OPS-R009.5)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.access.approval_decision import ApprovalRefusal
from arbora.api.domain.fleet.approval_meta import (
    APPROVAL_META_KEY,
    checked_approval_ref,
)
from arbora.api.domain.fleet.service_child import ServiceChildAdapter
from arbora.api.invoke.plan import approval_id_for
from arbora.api.ops import fleet
from arbora.fleet import multiplexer as multiplexer_module
from arbora.fleet import oauth_brokers, proxied_calls
from arbora.fleet.gateway_ops import (
    oauth_delegated_call_for_mux,
)
from tests.fleet.catalog_fixture import multiplexer_from_fixture
from tests.fleet.conftest import stdio_fleet_authority  # noqa: F401
from tests.fleet.test_multiplexer_schema_disclosure import SchemaSession
from tests.fleet.test_service_child import (
    REGISTRY_DIGEST,
    Journal,
    _admitted,
    _caller,
    _owner_ref,
)

PLAN_REF = "arbora_plan:" + "ab" * 24
APPROVAL_REF = approval_id_for(PLAN_REF)


class _MetaSession(SchemaSession):
    """Records the ``_meta`` each ``tools/call`` carries."""

    def __init__(self) -> None:
        super().__init__({}, SimpleNamespace(name="drop", meta={}))
        self.metas: list[Any] = []

    async def call_tool(
        self, name: str, arguments: dict[str, Any], meta: Any = None
    ) -> Any:
        self.metas.append(meta)
        return await super().call_tool(name, arguments)


FLEET_CALL = next(item for item in fleet.operations() if item.id == "fleet.call")


def _mux(tmp_path: Any, monkeypatch: Any, *, oauth: bool) -> tuple[Any, _MetaSession]:
    cfg: dict[str, Any] = {}
    mux = multiplexer_from_fixture(tmp_path / "catalog.json")
    mux._catalog = {"markets": cfg}
    mux._catalog_epoch = 4
    session = _MetaSession()

    async def open_one(_server: str, _cfg: dict[str, Any], _stack: Any) -> Any:
        return session

    monkeypatch.setattr(mux.transport, "_open_one_session", open_one)
    monkeypatch.setattr(mux, "load_catalog", lambda: {"markets": cfg})
    monkeypatch.setattr(
        multiplexer_module,
        "_prepare_runtime_child_policy",
        lambda current, config: (current, None),
    )
    monkeypatch.setattr(oauth_brokers, "oauth_gated", lambda _cfg: oauth)
    monkeypatch.setattr(proxied_calls, "oauth_gated", lambda _cfg: oauth)
    return mux, session


@pytest.mark.spec("ARBORA-OPS-R009.5")
@pytest.mark.usefixtures("stdio_fleet_authority")
@pytest.mark.parametrize("oauth", [False, True], ids=["service", "oauth"])
async def test_multiplexer_paths_set_the_approval_meta(
    tmp_path: Any, monkeypatch: Any, oauth: bool
) -> None:
    mux, session = _mux(tmp_path, monkeypatch, oauth=oauth)
    await mux.call_admitted_child_once("markets", "drop", {}, approval_ref=APPROVAL_REF)
    await mux.call_admitted_child_once("markets", "drop", {})
    assert session.metas == [{APPROVAL_META_KEY: APPROVAL_REF}, None]


@pytest.mark.spec("ARBORA-OPS-R009.5")
async def test_gateway_delegated_call_forwards_the_approval_ref(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import contextlib

    import arbora.security.actor_context as actor_context
    import arbora.security.session as session_module

    monkeypatch.setattr(
        session_module, "use_session", lambda _s: contextlib.nullcontext()
    )
    monkeypatch.setattr(actor_context, "use_actor", lambda _a: contextlib.nullcontext())
    seen: list[dict[str, Any]] = []

    class Mux:
        async def call_admitted_child_once(
            self, server: str, tool: str, arguments: dict, **kwargs: Any
        ) -> Any:
            seen.append(kwargs)
            return SimpleNamespace(is_error=False, model_dump=lambda **_k: {"ok": 1})

    actor = SimpleNamespace(authenticated=True, actor_id="alice", tenant_id="acme")
    caller = SimpleNamespace(
        session=SimpleNamespace(actor=actor), principal="alice", tenant="acme"
    )
    dispatch = oauth_delegated_call_for_mux(Mux())
    await dispatch("s", "t", {}, caller, approval_ref=APPROVAL_REF)
    await dispatch("s", "t", {}, caller)
    assert seen == [{"approval_ref": APPROVAL_REF}, {}]


@pytest.mark.spec("ARBORA-OPS-R009.5")
async def test_gateway_service_call_forwards_the_approval_ref() -> None:
    calls: list[dict[str, Any]] = []

    class Transport:
        async def call_service_child_once(
            self, record: Any, arguments: Any, **kwargs: Any
        ) -> Any:
            calls.append(kwargs)
            return {"ok": True}

    adapter = ServiceChildAdapter(
        journal=Journal(), transport=Transport(), admitted_tool=_admitted
    )
    await adapter(
        "s",
        "run",
        {},
        _caller(),
        _owner_ref(),
        REGISTRY_DIGEST,
        approval_ref=APPROVAL_REF,
    )
    assert calls == [{"approval_ref": APPROVAL_REF}]


class _Leases:
    """A control-lease view that answers by lease id."""

    def __init__(self, **by_id: Any) -> None:
        self.by_id = by_id

    async def get(self, *, tenant: str, lease_id: str) -> Any:
        return self.by_id.get(lease_id)


class _Approvals:
    """The host's approval check, answering or refusing every item."""

    def __init__(self, refusal: Exception | None = None, op_id: str = "fleet.call"):
        self.refusal, self.op_id = refusal, op_id

    async def approved(self, _tenant: str, _item: str) -> Any:
        if self.refusal is not None:
            raise self.refusal
        return None, SimpleNamespace(grant={"op_id": self.op_id})


FILED = {APPROVAL_REF: {"kind": "action.approval", "lease_id": APPROVAL_REF}}
DENIED = ApprovalRefusal("APPROVAL_DENIED", "approval_denied")


def _plan(gate_source: str) -> dict[str, Any]:
    return {"kind": "arbora.plan", "grant": {"gate_source": gate_source}}


async def _check(
    leases: _Leases, approvals: Any = None, key: str = f"plan:{PLAN_REF}"
) -> str:
    return await checked_approval_ref(
        leases,
        lambda: approvals or _Approvals(),
        tenant="acme",
        idempotency_key=key,
        op_id="fleet.call",
    )


@pytest.mark.spec("ARBORA-OPS-R009.5")
async def test_destructive_call_carries_approval_ref() -> None:
    """A plan-confirmed ``fleet.call`` hands the plan's checked approval to the gateway."""
    got: list[Any] = []

    class Gateway:
        async def call(self, *_args: Any, **kwargs: Any) -> Any:
            got.append(kwargs.get("approval_ref"))
            return {}

    op = next(o for o in fleet.specs() if o.id == "fleet.call")
    params = {"server": "s", "tool": "drop", "arguments": {}}
    for key in (f"plan:{PLAN_REF}", "idem-1", None):
        context = SimpleNamespace(
            caller=SimpleNamespace(tenant="acme"),
            client=SimpleNamespace(control_leases=_Leases(**FILED)),
            services={"fleet_gateway": Gateway()},
            operation_services=SimpleNamespace(approvals=_Approvals()),
            service_identity=False,
            owner="alice",
            fleet_decision=None,
            registry_digest="",
            idempotency_key=key,
        )
        await fleet.handle_fleet_call(context, params, op)
    assert got == [APPROVAL_REF, "", ""]


@pytest.mark.spec("ARBORA-OPS-R009.5")
async def test_granted_approval_returns_its_reference() -> None:
    assert await _check(_Leases(**FILED)) == APPROVAL_REF
    assert await _check(_Leases(), key="idem-1") == ""


@pytest.mark.spec("ARBORA-OPS-R009.5")
@pytest.mark.spec("ARBORA-OPS-R918.15")
@pytest.mark.parametrize(
    ("approvals", "code"),
    [
        (_Approvals(DENIED), "APPROVAL_DENIED"),
        (_Approvals(op_id="fleet.other"), "PLAN_MISMATCH"),
    ],
    ids=["refused-by-the-check", "wrong-op"],
)
async def test_refused_approval_never_reaches_the_connector(
    approvals: _Approvals, code: str
) -> None:
    with pytest.raises(ApprovalRefusal) as refused:
        await _check(_Leases(**FILED), approvals)
    assert refused.value.code == code


@pytest.mark.spec("ARBORA-OPS-R009.5")
async def test_absent_approval_refuses_only_an_engine_gated_plan() -> None:
    gated = _Leases(**{PLAN_REF: _plan("engine")})
    absent = ApprovalRefusal("APPROVAL_REQUIRED", "approval_absent")
    with pytest.raises(ApprovalRefusal, match="approval_absent"):
        await _check(gated, _Approvals(absent))
    assert await _check(_Leases(**{PLAN_REF: _plan("default")})) == ""


@pytest.mark.spec("ARBORA-OPS-R009.5")
async def test_handler_refuses_before_the_gateway_call() -> None:
    from arbora.api.invoke.pipeline import OperationRefused

    calls: list[Any] = []

    class Gateway:
        async def call(self, *_args: Any, **_kwargs: Any) -> Any:
            calls.append(1)
            return {}

    op = next(o for o in fleet.specs() if o.id == "fleet.call")
    context = SimpleNamespace(
        caller=SimpleNamespace(tenant="acme"),
        client=SimpleNamespace(control_leases=_Leases(**FILED)),
        services={"fleet_gateway": Gateway()},
        operation_services=SimpleNamespace(approvals=_Approvals(DENIED)),
        service_identity=False,
        owner="alice",
        fleet_decision=None,
        registry_digest="",
        idempotency_key=f"plan:{PLAN_REF}",
    )
    with pytest.raises(OperationRefused) as refused:
        await fleet.handle_fleet_call(
            context, {"server": "s", "tool": "drop", "arguments": {}}, op
        )
    assert refused.value.code == "APPROVAL_DENIED"
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R009.5")
async def test_a_call_without_a_plan_key_never_reads_the_lease_store() -> None:
    """No ``plan:`` key means no approval: the call needs no lease client at all."""
    context = SimpleNamespace(
        client=object(),
        caller=SimpleNamespace(tenant="t"),
        idempotency_key=None,
    )
    op = FLEET_CALL

    assert await fleet._approval_ref(context, {}, op) == ""
