"""The audit adapter forwards screening and hook evidence (ARBORA-OPS-R042.5, R009.9)."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from test_invoke_contract import caller

from arbora.api.invoke import audit_evidence
from arbora.api.invoke.audit import run_audit_event
from arbora.api.invoke.eg_audit import EgAuditAdapter, ProcessAudit
from arbora.api.registry import AuditClass

PROCESS = {"principal": "svc:arbora", "tenant": "tenant:one"}
ACTOR = {
    "actor": "person:one",
    "actor_kind": "human",
    "actor_credential": "session",
}
EVENT = {
    "tenant": "tenant:one",
    "principal": "person:one",
    "plan_digest": "b" * 64,
    "op": "example.write",
    "surface": "http",
    "request_id": "request:one",
    "screen_verdict": "flagged",
    "finding_classes": "perception",
    "rule_ids": "screen.perception.hidden_text",
    "redaction_count": "1",
    "action_class": "fleet.call:wiki:page_get",
    "client": "page",
    "standing_authorization": "monitoring-alert",
    "subject": "person:two",
    "subject_session": "sess:two",
    "confirmed_by": "person",
    "confirmation": "at=1; amr=otp",
    "release": "unproven",
    "approval": "absent",
    "platform": "telegram",
    "link": "link-1",
    "hooks": "pre:allow;post:allow|x" + "y" * 300,
    "refusal": "POLICY_DENIED",
    "free_in_run": "always",
}


def _adapter(append: Any) -> EgAuditAdapter:
    @contextmanager
    def context(_claims: Any):
        yield

    async def client(_tenant: str) -> Any:
        return SimpleNamespace(
            admin=SimpleNamespace(audit_append=append), use_verified_context=context
        )

    return EgAuditAdapter(ProcessAudit(client, lambda _tenant: PROCESS))


def _receipt(status: str) -> dict[str, Any]:
    return {
        "graph": "tenant:one",
        "seq": 7 if status == "reserved" else 8,
        "entry_sha256": "a" * 64,
        "replayed": False,
        "reservation_seq": 7,
        "outcome_seq": None if status == "reserved" else 8,
    }


@pytest.mark.spec("ARBORA-OPS-R042.5", "ARBORA-OPS-R009.9")
def test_evidence_is_forwarded_in_the_engine_bounds() -> None:
    seen: list[dict[str, Any]] = []

    async def append(
        *, op, surface, params_sha256, status, request_id, audit_class, evidence=None
    ):
        seen.append({"status": status, "evidence": evidence})
        return _receipt(status)

    asyncio.run(_adapter(append).preflight(EVENT, AuditClass.EVENT, caller()))
    evidence = seen[0]["evidence"]
    assert set(evidence) == {*EgAuditAdapter.EVIDENCE_KEYS, *ACTOR}
    assert (
        evidence["screen_verdict"] == "flagged" and evidence["redaction_count"] == "1"
    )
    hooks = evidence["hooks"]
    assert "|" not in hooks and ";" not in hooks and len(hooks.encode()) <= 256
    # These sets never meet in one entry, and the engine takes sixteen keys.
    alone = (
        {"standing_authorization"},
        {"subject", "subject_session"},
        {"refusal"},
        {"free_in_run"},
    )
    assert len(evidence) - sum(map(len, alone)) <= 16


@pytest.mark.spec("ARBORA-OPS-R009.9")
def test_an_undeclared_key_refuses_the_entry() -> None:
    async def append(**_fields: Any) -> Any:
        raise AssertionError("nothing is sent")

    with pytest.raises(ValueError, match="undeclared audit evidence: forgotten"):
        asyncio.run(
            _adapter(append).preflight(
                {**EVENT, "forgotten": "1"}, AuditClass.EVENT, caller()
            )
        )


@pytest.mark.spec("ARBORA-OPS-R009.9")
def test_every_producer_names_only_declared_keys() -> None:
    """Each operation with evidence of its own, and the entry of a run."""
    denied = SimpleNamespace(code="POLICY_DENIED", details={}, value={})
    produced = {
        key
        for op_id in audit_evidence._BUILDERS
        for key in audit_evidence.result_evidence(op_id, {}, denied, caller())
    }
    assert produced == audit_evidence.RESULT_KEYS
    run = run_audit_event({"id": "run-1"}, caller(), params={}, surface="http")
    assert run.keys() | produced <= EgAuditAdapter.KNOWN_KEYS


@pytest.mark.spec("ARBORA-OPS-R042.5", "ARBORA-OPS-R009.9")
def test_an_event_with_no_evidence_names_the_caller_only() -> None:
    seen: list[Any] = []

    async def append(*, evidence, status, **_fields):
        seen.append(evidence)
        return _receipt(status)

    bare = {k: v for k, v in EVENT.items() if k not in EgAuditAdapter.EVIDENCE_KEYS}
    asyncio.run(_adapter(append).preflight(bare, AuditClass.EVENT, caller()))
    assert seen == [ACTOR]


class _Entries:
    """The entries as the engine keeps them: an end stands, and another one is refused."""

    def __init__(self) -> None:
        self.reserved: dict[str, int] = {}
        self.ended: dict[str, tuple[int, str]] = {}

    async def append(self, *, status: str, request_id: str, **_: Any) -> dict[str, Any]:
        after = len(self.reserved) + len(self.ended) + 1
        if status == "reserved":
            seq = self.reserved.setdefault(request_id, after)
        else:
            seq, held = self.ended.setdefault(request_id, (after, status))
            if held != status:
                raise RuntimeError("AUDIT_IDEMPOTENCY_CONFLICT")
        return {
            **_receipt(status),
            "seq": seq,
            "reservation_seq": self.reserved[request_id],
            "outcome_seq": self.ended.get(request_id, (None,))[0],
        }


def _attempt(adapter: EgAuditAdapter, code: str) -> None:
    async def both() -> None:
        reference = await adapter.preflight(EVENT, AuditClass.EVENT, caller())
        ended = {**EVENT, "audit_ref": reference, "result_status": code}
        await adapter.write(ended, AuditClass.EVENT, caller())

    asyncio.run(both())


@pytest.mark.spec("ARBORA-OPS-R009.19")
def test_a_call_that_is_sent_again_after_a_refusal_has_an_entry_of_its_own() -> None:
    entries = _Entries()
    adapter = _adapter(entries.append)
    _attempt(adapter, "UNAVAILABLE")
    _attempt(adapter, "OK")
    assert [status for _seq, status in entries.ended.values()] == ["error", "ok"]
    assert entries.reserved.keys() == entries.ended.keys()


@pytest.mark.spec("ARBORA-OPS-R009.19")
def test_an_entry_that_is_still_open_is_taken_up_and_a_foreign_one_never() -> None:
    entries = _Entries()
    adapter = _adapter(entries.append)
    first = asyncio.run(adapter.preflight(EVENT, AuditClass.EVENT, caller()))
    assert asyncio.run(adapter.preflight(EVENT, AuditClass.EVENT, caller())) == first
    assert len(entries.reserved) == 1
    foreign = {**EVENT, "audit_ref": f'["{"c" * 64}",1]', "result_status": "OK"}
    with pytest.raises(ValueError, match="invalid audit reservation"):
        asyncio.run(adapter.write(foreign, AuditClass.EVENT, caller()))
    assert not entries.ended
