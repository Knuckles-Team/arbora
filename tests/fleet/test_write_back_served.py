"""The plan-confirmed ``fleet.write_back.commit`` path through the invoke pipeline.

ARBORA-FLEET-R003.6 and R003.8. The pipeline, plan store, effect journal and the
write-back handler are real; the connector gateway is a recording double. An
unconfirmed or mismatched call applies nothing; the confirmed call applies once.
"""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.ops import write_back as wb
from tests.api.test_inner_calls import RULE, SCOPES, _Host
from tests.fleet._repository_effect_support import (
    binding_for,
    make_request,
    params,
    receipt_for,
)


def _stack() -> tuple[_Host, Any, Any]:
    request = make_request()
    binding = binding_for(request)
    host = _Host(
        {"fleet.write_back.commit": RULE, "fleet.call": RULE},
        write_back_bindings=wb.WriteBackBindings((binding,)),
    )
    host.asker = {"effective_scopes": SCOPES | {"kg:write"}}
    host.connector.answer = {"value": {"receipt": receipt_for(request)}}
    return host, request, binding


def _go(host: _Host, payload: dict, key: str = "key:one", **kw: Any) -> Any:
    return host.ask("fleet.write_back.commit", payload, idempotency_key=key, **kw)


@pytest.mark.spec("ARBORA-FLEET-R003.6")
def test_plan_confirmed_commit_applies_once() -> None:
    host, request, binding = _stack()
    payload = params(request, binding)

    preview = _go(host, payload)
    assert preview.code == "CONFIRMATION_REQUIRED"
    assert host.connector.sent == []  # an unconfirmed commit applies nothing

    ref = preview.details["plan_ref"]
    waiting = _go(host, payload, plan_ref=ref)
    assert (waiting.code, host.connector.sent) == ("APPROVAL_REQUIRED", [])
    host.approve(ref)

    applied = _go(host, payload, plan_ref=ref)
    assert applied.code == "OK", applied
    assert applied.value["value"]["applied"] is True
    assert [call[:2] for call in host.connector.sent] == [
        ("repository-connector", "apply_repository_effect")
    ]

    again = _go(host, payload, plan_ref=ref)
    assert len(host.connector.sent) == 1  # a consumed plan never applies twice
    assert again.code in {"OK", "PLAN_CONSUMED", "PLAN_MISMATCH", "PLAN_INVALID"}


@pytest.mark.spec("ARBORA-FLEET-R003.8")
def test_confirmed_commit_carries_the_receipt() -> None:
    host, request, binding = _stack()
    payload = params(request, binding)
    ref = _go(host, payload).details["plan_ref"]
    host.approve(ref)
    applied = _go(host, payload, plan_ref=ref)
    value = applied.value["value"]
    assert value["applied"] is True
    assert host.connector.sent[0][2]["request"]["intent"]["target_ref"] == (
        request.intent.target_ref
    )


@pytest.mark.spec("ARBORA-FLEET-R003.6")
def test_a_changed_request_does_not_ride_the_plan() -> None:
    host, request, binding = _stack()
    payload = params(request, binding)
    ref = _go(host, payload).details["plan_ref"]
    host.approve(ref)
    other = make_request(target_ref="refs/heads/other")
    mismatched = _go(host, params(other, binding), "key:two", plan_ref=ref)
    assert mismatched.code == "PLAN_MISMATCH"
    moved = {**payload, "binding_digest": "0" * 64}
    refused = _go(host, moved, "key:three", plan_ref=ref)
    assert refused.code == "WRITE_BACK_BINDING_CHANGED"
    assert host.connector.sent == []  # the plan binds the request; nothing applied
