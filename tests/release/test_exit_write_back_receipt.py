"""Exit obligation ``write_back_receipt``: a confirmed commit returns the journal receipt (ARBORA-RELEASE-R003.6)."""

from __future__ import annotations

import pytest

from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.api.ops import write_back as wb
from tests.fleet._repository_effect_support import (
    FakeGateway,
    context,
    params,
    receipt_for,
)
from tests.fleet.test_write_back_served import _go, _stack


@pytest.mark.spec("ARBORA-RELEASE-R003.6")
def test_confirmed_commit_returns_the_engine_journal_receipt() -> None:
    host, request, binding = _stack()
    payload = params(request, binding)
    ref = _go(host, payload).details["plan_ref"]
    host.approve(ref)

    first = _go(host, payload, plan_ref=ref).value["value"]
    assert first["applied"] is True
    assert first["request_digest"] == request.change_set.change_set_digest
    held = receipt_for(request)
    assert first["receipt"]["idempotency_key"] == held["idempotency_key"]
    # The connector gets the approval that the person gave for this plan.
    assert host.connector.references == [approval_id_for(ref)]

    # The journal has the whole call, so a repeated one changes nothing.
    _go(host, payload, plan_ref=ref)
    assert len(host.connector.sent) == 1


@pytest.mark.spec("ARBORA-RELEASE-R003.6")
async def test_a_preview_applies_nothing() -> None:
    _host, request, binding = _stack()
    gateway = FakeGateway({})
    (preview,) = [op for op in wb.operations() if op.id.endswith("preview")]
    bound = context(bindings=wb.WriteBackBindings((binding,)), gateway=gateway, key="k")
    shown = await wb.handle_write_back_preview(bound, params(request, binding), preview)
    assert shown["value"]["applied"] is False and gateway.calls == []
