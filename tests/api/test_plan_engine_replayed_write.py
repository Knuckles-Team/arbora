"""Every write can be previewed, confirmed and executed once (ARBORA-OPS-R867.2)."""

from __future__ import annotations

import pytest
from test_invoke_contract import operation, run, setup_services

from arbora.api.errors import to_envelope

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.2")

_ENGINE_OWNER = {"example.write": "medulla:graph"}


def _engine_replayed_services(**changes):
    # The engine replays this write by key; no journal operation list names it.
    return setup_services(
        operation(),
        native_idempotency=_ENGINE_OWNER,
        external_effect_operations=frozenset(),
        **changes,
    )


def test_an_engine_replayed_write_previews_confirms_and_executes_once() -> None:
    services, runtime, _, _, _ = _engine_replayed_services()

    preview = run(services, idempotency_key="k", require_plan=True)

    assert preview.code == "CONFIRMATION_REQUIRED" and not runtime.calls
    ref = preview.details["plan_ref"]
    executed = run(services, plan_ref=ref, require_plan=True)
    assert executed.code == "OK" and len(runtime.calls) == 1
    # The same plan replays; it never runs the effect a second time.
    assert run(services, plan_ref=ref, require_plan=True) == executed
    assert len(runtime.calls) == 1


def test_an_engine_replayed_write_without_a_plan_keeps_its_engine_owner() -> None:
    services, runtime, _, journal, _ = _engine_replayed_services()

    assert run(services, idempotency_key="k").code == "OK"

    assert len(runtime.calls) == 1
    # The engine settles the replay: nothing was reserved in the journal.
    assert not journal.rows


def test_with_no_journal_a_plan_gated_write_refuses_with_its_typed_reason() -> None:
    services, runtime, _, _, _ = _engine_replayed_services(effects=None)

    refused = run(services, idempotency_key="k", require_plan=True)

    assert refused.code == "UNAVAILABLE" and not runtime.calls
    _status, envelope = to_envelope(
        refused, op="example.write", request_id="r1", registry_digest="d1"
    )
    assert envelope["error"]["details"] == {
        "reason": "confirmed_replay_authority_unavailable"
    }
