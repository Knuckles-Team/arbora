"""ARBORA-PTE-R003: per-call governance and privacy-safe audit records.

T-003/T-007: a two-call program through the fleet gateway writes one record
per call with caller-bound digests, counts and timing under the run's trace;
a call whose item authority was revoked between the two calls refuses at call
time; and no record -- per-call or run-level -- carries program text or
argument values.
"""

from __future__ import annotations

import json
import re

import pytest

from arbora.api.ops import composed_execution
from arbora.api.ops.composed_execution import ProgramRunParams, handle_execution_run
from tests._execution_support import (
    FakeAuditServices,
    FakeGateway,
    FakeTool,
    execution_context,
)

pytestmark = pytest.mark.spec("ARBORA-PTE-R003")

_OP = composed_execution.operations()[0]

_DIGEST = re.compile(r"^[A-Za-z_]+[0-9a-f]{64}$")
_PROG_MARKER = "PROGTEXT_MARKER"
_ARG_MARKER = "ARGVAL_MARKER"


def _event_identities(audit: FakeAuditServices) -> list[tuple[str, str, str]]:
    """Each persisted audit event's operation, principal and tenant, in order."""
    return [(e["op"], e["principal"], e["tenant"]) for e in audit.events]


async def test_each_call_records_privacy_safe_digests() -> None:
    gateway = FakeGateway(
        {
            ("srv", "read_a"): FakeTool(result={"value": "alpha"}),
            ("srv", "read_b"): FakeTool(result={"value": "beta"}),
        }
    )
    audit = FakeAuditServices()
    context = execution_context(gateway=gateway, audit_services=audit)
    program = (
        f"# {_PROG_MARKER}\n"
        f"a = await call_tool('srv/read_a', {{'q': '{_ARG_MARKER}'}})\n"
        "b = await call_tool('srv/read_b', {'q': 'second'})\n"
        "return [a, b]\n"
    )
    params = ProgramRunParams(
        program=program, tool_names=["srv/read_a", "srv/read_b"]
    ).model_dump(mode="json")
    outcome = await handle_execution_run(context, params, _OP)
    value = outcome["value"]
    records = value["tool_calls"]
    assert len(records) == 2
    for index, record in enumerate(records, start=1):
        assert record["status"] == "ok"
        assert record["sequence"] == index
        assert _DIGEST.match(record["args_digest"])
        assert _DIGEST.match(record["result_digest"])
        assert record["args_character_count"] > 0
        assert record["result_character_count"] > 0
        assert record["duration_ms"] >= 0
        # The canonical builder blanks content: digests and counts only.
        assert record["args"] == ""
        assert record["result"] == ""
    assert value["result"] == [{"value": "alpha"}, {"value": "beta"}]
    # Each inner call is a governed fleet.call: its own audit event persists
    # through the pipeline, as the caller, then the run-level event closes.
    assert _event_identities(audit) == [
        ("fleet.call", "caller-a", "tenant-a"),
        ("fleet.call", "caller-a", "tenant-a"),
        ("execution.run", "caller-a", "tenant-a"),
    ]
    # The run-level event carries identifiers, never program text or values.
    event = audit.events[-1]
    assert event["run_id"] == value["run_id"]
    assert event["trace_id"] == value["trace_id"]
    assert event["principal"] == "caller-a"
    assert event["tenant"] == "tenant-a"
    assert event["op"] == "execution.run"
    assert event["result_status"] == "ok"
    everything = json.dumps({"records": records, "events": audit.events})
    assert _PROG_MARKER not in everything
    assert _ARG_MARKER not in everything


async def test_a_revoked_call_refuses_at_call_time() -> None:
    gateway = FakeGateway(
        {
            ("srv", "read_a"): FakeTool(result={"value": "alpha"}),
            ("srv", "read_b"): FakeTool(result={"value": "beta"}),
        }
    )

    def revoke(_server: str, _tool: str) -> None:
        gateway.tools[("srv", "read_b")].decision_error = PermissionError(
            "fleet call denied by policy"
        )

    gateway.on_call_done = revoke
    audit = FakeAuditServices()
    context = execution_context(gateway=gateway, audit_services=audit)
    program = (
        f"# {_PROG_MARKER}\n"
        "a = await call_tool('srv/read_a', {})\n"
        "try:\n"
        "    await call_tool('srv/read_b', {})\n"
        "except Exception as exc:\n"
        "    return {'first': a, 'second_code': getattr(exc, 'code', None)}\n"
    )
    params = ProgramRunParams(
        program=program, tool_names=["srv/read_a", "srv/read_b"]
    ).model_dump(mode="json")
    outcome = await handle_execution_run(context, params, _OP)
    value = outcome["value"]
    # The revoked call refused at call time; the first call still composed.
    assert value["result"]["second_code"] == "POLICY_DENIED"
    assert [(server, tool) for server, tool, _, _ in gateway.calls] == [
        ("srv", "read_a")
    ]
    records = value["tool_calls"]
    assert len(records) == 2
    assert records[1]["status"] == "error"
    assert _DIGEST.match(records[1]["error_digest"])
    assert records[1]["result"] == ""
    everything = json.dumps({"records": records, "events": audit.events})
    assert _PROG_MARKER not in everything
