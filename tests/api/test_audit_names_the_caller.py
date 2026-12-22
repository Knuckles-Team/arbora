"""Arbora writes the audit entry itself and names who acted (ARBORA-OPS-R036.1)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from test_audit_evidence_forwarded import EVENT, PROCESS, _receipt
from test_invoke_contract import caller

from arbora.api.invoke.eg_audit import EgAuditAdapter, ProcessAudit
from arbora.api.registry import AuditClass

pytestmark = pytest.mark.spec("ARBORA-OPS-R036.1")
RUN_AGENT = "agent:researcher:run-7"


class Engine:
    """Notes each entry with the identity of the request that carried it."""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self._as: Any = None
        self.admin = SimpleNamespace(audit_append=self._append)

    @contextmanager
    def use_verified_context(self, claims: Any) -> Iterator[None]:
        before, self._as = self._as, claims
        try:
            yield
        finally:
            self._as = before

    async def _append(self, **entry: Any) -> dict[str, Any]:
        self.entries.append({"as": self._as, **entry})
        return _receipt(entry["status"])


def _write(who: Any, **event: str) -> dict[str, Any]:
    engine = Engine()

    async def client(_tenant: str) -> Any:
        return engine

    adapter = EgAuditAdapter(ProcessAudit(client, lambda _tenant: PROCESS))
    named = {**EVENT, "principal": who.principal, "request_id": who.request_id}

    async def write() -> None:
        # The operation itself runs in the caller's context, also around the entry.
        with engine.use_verified_context(who.engine_claims):
            await adapter.preflight({**named, **event}, AuditClass.EVENT, who)

    asyncio.run(write())
    return engine.entries[0]


def test_the_entry_is_the_process_s_and_names_the_person_the_client_and_the_run() -> (
    None
):
    person = caller()
    claims = {**person.engine_claims, "agent_id": RUN_AGENT}
    session = SimpleNamespace(actor=SimpleNamespace(client="console"))
    entry = _write(
        replace(person, engine_claims=claims, session=session), run_id="run-7"
    )
    assert entry["as"] == PROCESS
    named = {
        k: entry["evidence"][k] for k in entry["evidence"] if k.startswith("actor")
    }
    assert named == {
        "actor": "person:one",
        "actor_kind": "human",
        "actor_credential": "session",
        "actor_client": "console",
        "actor_agent": RUN_AGENT,
    }
    assert entry["evidence"]["run_id"] == "run-7" and entry["surface"] == "http"


def test_a_name_in_the_request_changes_nothing() -> None:
    entry = _write(caller(), actor="somebody:else", actor_client="forged")
    assert entry["evidence"]["actor"] == "person:one"
    assert "actor_client" not in entry["evidence"]


def test_an_event_of_another_person_is_refused() -> None:
    with pytest.raises(ValueError, match="identity mismatch"):
        _write(caller(), principal="somebody:else")


def test_two_people_with_one_request_id_have_two_entries() -> None:
    first, second = caller(), replace(caller(), principal="person:two")
    assert _write(first)["request_id"] != _write(second)["request_id"]


@pytest.mark.parametrize("name", ["a|b", "a;b", "p" * 257])
def test_a_name_that_can_not_be_recorded_whole_refuses_the_entry(name: str) -> None:
    with pytest.raises(ValueError, match="audit actor can not be recorded"):
        _write(replace(caller(), principal=name))
