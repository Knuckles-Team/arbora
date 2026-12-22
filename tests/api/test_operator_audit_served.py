"""The operator audit port writes and reads the engine's operator chain (ARBORA-OPS-R052.5).

The engine serves ``AuditAppend`` of class ``operator`` and ``AuditList``; the one
``EngineOperatorAudit`` port writes as the process, names the caller, reads as the
verified caller, and the served host composes it unconditionally.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from test_invoke_contract import caller

from arbora.api.invoke.eg_audit import ProcessAudit
from arbora.api.ops.operator_audit import EngineOperatorAudit


def _sent(monkeypatch: pytest.MonkeyPatch, answer: Any = None) -> list[tuple[str, Any]]:
    import arbora.api.ops.engine_calls as engine

    sent: list[tuple[str, Any]] = []

    async def send(context: Any, method: str, params: dict[str, Any], **_: Any) -> Any:
        sent.append((method, params))
        return answer

    monkeypatch.setattr(engine, "engine_send", send)
    return sent


def _call_context() -> Any:
    return SimpleNamespace(surface="http", caller=caller(request_id="req-9"))


def _process(written: list[dict[str, Any]]) -> ProcessAudit:
    """The process's client: it notes each entry with the identity that sent it."""

    @contextmanager
    def context(claims: Any) -> Iterator[None]:
        who.append(claims["principal"])
        yield

    async def append(**entry: Any) -> None:
        written.append({"as": who[-1], **entry})

    async def client(_tenant: str) -> Any:
        admin = SimpleNamespace(audit_append=append)
        return SimpleNamespace(admin=admin, use_verified_context=context)

    who: list[str] = []
    return ProcessAudit(client, lambda _tenant: {"principal": "svc:arbora"})


@pytest.mark.spec("ARBORA-FLEET-R133")
@pytest.mark.spec("ARBORA-OPS-R052.5")
async def test_the_port_writes_and_reads_the_engine_operator_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = {
        "graph": "g",
        "records": [{"seq": 4, "entry_sha256": "a" * 64, "event_line": "line"}],
        "next_after_seq": None,
    }
    sent = _sent(monkeypatch, page)
    written: list[dict[str, Any]] = []
    port = EngineOperatorAudit(_process(written))
    await port.record_withheld(_call_context(), withheld=3, request_id="req-9")
    ((params),) = written
    assert {"as": "svc:arbora", "audit_class": "operator"}.items() <= params.items()
    assert params["evidence"]["withheld_count"] == "3"
    assert params["evidence"]["actor"] == "person:one"
    assert params["request_id"] == "req-9" and params["surface"] == "http"
    assert sent == []
    record = await port.read(_call_context(), request_id="req-9")
    assert sent == [
        ("AuditList", {"chain": "operator", "request_id": "req-9", "limit": 1})
    ]
    assert record == {
        "request_id": "req-9",
        "seq": 4,
        "entry_sha256": "a" * 64,
        "event_line": "line",
    }
    _sent(monkeypatch, {"graph": "g", "records": [], "next_after_seq": None})
    assert await port.read(_call_context(), request_id="req-none") is None


@pytest.mark.spec("ARBORA-OPS-R052.5")
def test_the_served_host_composes_the_operator_audit_port() -> None:
    from arbora.mcp_server.served_invocation import _with_operator_audit

    composed = _with_operator_audit({}, _process([]))
    assert composed is not None
    assert isinstance(composed["operator_audit"], EngineOperatorAudit)
    own = object()
    rebound = _with_operator_audit({"operator_audit": own}, _process([]))
    assert rebound is not None
    assert rebound["operator_audit"] is own
    assert _with_operator_audit(None, _process([])) is None
