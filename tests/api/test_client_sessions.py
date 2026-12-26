"""Who writes and who reads the record of a client's session (ARBORA-IDENTITY-R026.2)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.api.errors import EngineRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import client_sessions
from arbora.api.ops.identity import (
    handle_clients_get,
    handle_clients_list,
    handle_sessions_revoke,
)
from arbora.identity.client_session import session_node_id
from arbora.mcp_server.served_engine import ServedEngine
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.session import GraphSession, use_session
from tests.identity._session_fakes import TENANT, caller, context

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R026.2")

#: The handlers do not read their own declaration.
OP: Any = None
#: A person who may read rows in the engine.
READER = frozenset({"identity:self", "node:read"})


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """The writes of a served engine, with the client that each one went through."""
    written: list[tuple[Any, ...]] = []

    def create(client: Any, node: str, label: str, body: Any, *, key: str) -> bool:
        written.append((client, node, label, dict(body)))
        return True

    monkeypatch.setattr(ServedEngine, "_create", staticmethod(create))
    monkeypatch.setattr(
        ServedEngine, "process_read_client", lambda _self, graph: ("process", graph)
    )
    return written


def _session() -> GraphSession:
    actor = ActorContext(
        actor_id="usr:ada",
        actor_type=ActorType.HUMAN,
        tenant_id=TENANT,
        authenticated=True,
        used_by=SessionUse.REQUEST,
    )
    return GraphSession(actor=actor, tenant=TENANT, graph="g")


def test_the_process_writes_the_record_of_the_verified_person(
    served: list[tuple[Any, ...]],
) -> None:
    engine = ServedEngine(object())
    own = {"principal": "usr:ada", "tenant": TENANT}
    with use_session(_session()):
        assert engine.create_client_session("n", "ClientSession", own)
        for label, record in (
            ("ClientSession", {**own, "principal": "usr:bob"}),
            ("ClientSession", {**own, "tenant": "tenant:two"}),
            ("Fact", own),
        ):
            with pytest.raises(ValueError, match="not the session record"):
                engine.create_client_session("n", label, record)
    assert served == [(("process", "g"), "n", "ClientSession", own)]


class TwoWriters:
    """An engine that shows each record to its writer only."""

    def __init__(self) -> None:
        self.process: dict[str, dict[str, Any]] = {}
        self.own: dict[str, dict[str, Any]] = {}
        self.refuses = False
        self.asked: list[str] = []
        self.changed: list[str] = []

    def add(self, held: dict[str, dict[str, Any]], who: str, session_id: str) -> None:
        record = {"principal": who, "tenant": TENANT, "session_id": session_id}
        held[session_node_id(TENANT, session_id)] = record

    @staticmethod
    def _answer(held: dict[str, Any], method: str, params: dict[str, Any]) -> Any:
        if method == "GetNodePropertiesBatch":
            nodes = [n for n in params["node_ids"] if n in held]
        else:
            after = params["after"] or ""
            nodes = sorted(n for n in held if n > after)[: params["limit"]]
        return [[n, msgpack.packb(held[n])] for n in nodes]

    async def as_caller(self, context: Any, method: str, params: Any) -> Any:
        self._admit(context.caller.effective_scopes)
        return self._answer(self.own, method, params)

    def _admit(self, scopes: frozenset[str]) -> None:
        if self.refuses or "node:read" not in scopes:
            raise EngineRefusal("ACCESS_DENIED")

    async def as_process(
        self, _context: Any, method: str, params: Any, *, scope: str
    ) -> Any:
        assert scope == "node:read"
        self.asked.append(method)
        return self._answer(self.process, method, params)


@pytest.fixture
def records(monkeypatch: pytest.MonkeyPatch) -> TwoWriters:
    engine = TwoWriters()
    monkeypatch.setattr(client_sessions, "engine_send", engine.as_caller)
    monkeypatch.setattr(client_sessions, "engine_send_as_process", engine.as_process)
    return engine


def _pages(who: SimpleNamespace, limit: int) -> list[list[str]]:
    pages, cursor = [], None
    while True:
        params = {"limit": limit, "cursor": cursor}
        answer: Any = asyncio.run(handle_clients_list(context(who), params, OP))
        pages.append([row["session_id"] for row in answer["value"]["clients"]])
        cursor = answer["value"]["next_cursor"]
        if cursor is None:
            return pages


def test_a_person_pages_through_their_own_records_of_both_writers(
    records: TwoWriters,
) -> None:
    for number in range(9):
        who = "usr:ada" if number % 3 == 0 else "usr:bob"
        records.add(records.process, who, f"s{number}")
    records.add(records.own, "usr:ada", "s2x")
    ada = caller("usr:ada", scopes=READER)
    assert _pages(ada, 2) == [["s0", "s2x"], ["s3", "s6"]]


def test_a_person_without_the_right_to_read_rows_sees_only_their_own_records(
    records: TwoWriters,
) -> None:
    records.add(records.process, "usr:ada", "s1")
    records.add(records.process, "usr:bob", "s2")
    ada = caller("usr:ada", scopes=frozenset({"identity:self"}))
    assert _pages(ada, 5) == [["s1"]]
    with pytest.raises(OperationRefused, match="CLIENT_NOT_FOUND"):
        asyncio.run(handle_clients_get(context(ada), {"session_id": "s2"}, OP))


def test_a_refusal_of_the_engine_is_no_empty_list(records: TwoWriters) -> None:
    records.refuses = True
    with pytest.raises(EngineRefusal):
        _pages(caller("usr:ada", scopes=READER), 5)


def test_somebody_elses_record_is_as_absent_as_none(records: TwoWriters) -> None:
    records.add(records.process, "usr:bob", "s1")
    ask = {"session_id": "s1"}
    shown: Any = asyncio.run(handle_clients_get(context(caller("usr:bob")), ask, OP))
    assert shown["value"]["client"]["principal"] == "usr:bob"
    with pytest.raises(Exception, match="CLIENT_NOT_FOUND"):
        asyncio.run(handle_clients_get(context(caller("usr:ada")), ask, OP))


def test_the_asked_page_does_not_set_the_number_of_questions(
    records: TwoWriters,
) -> None:
    for number in range(300):
        records.add(records.process, "usr:bob", f"s{number:03}")
    records.add(records.process, "usr:ada", "t1")
    records.add(records.process, "usr:ada", "t2")
    ada = caller("usr:ada", scopes=frozenset({"identity:self"}))
    params = {"limit": 1, "cursor": None}
    answer: Any = asyncio.run(handle_clients_list(context(ada), params, OP))
    assert [row["session_id"] for row in answer["value"]["clients"]] == ["t1"]
    assert answer["value"]["next_cursor"] == session_node_id(TENANT, "t1")
    assert records.asked == ["GetNodesByLabel"]


def test_one_request_reads_a_limited_number_of_pages(
    records: TwoWriters, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client_sessions, "_PAGE", 2)
    monkeypatch.setattr(client_sessions, "_PAGES", 3)
    records.add(records.process, "usr:ada", "a1")
    for number in range(20):
        records.add(records.process, "usr:bob", f"s{number:02}")
    ada = context(caller("usr:ada", scopes=frozenset({"identity:self"})))
    params: dict[str, Any] = {"limit": 5, "cursor": None}
    first: Any = asyncio.run(handle_clients_list(ada, params, OP))
    # There may be more, so the answer does not look complete.
    params["cursor"] = first["value"]["next_cursor"]
    assert params["cursor"] == session_node_id(TENANT, "a1")
    assert len(records.asked) == 3
    with pytest.raises(OperationRefused) as refused:
        asyncio.run(handle_clients_list(ada, params, OP))
    assert refused.value.code == "UNAVAILABLE"
    assert "s0" not in str(refused.value.details)
    assert len(records.asked) == 6


@pytest.mark.spec("ARBORA-IDENTITY-R029.5")
def test_a_record_of_another_writer_stops_nobody_elses_runs(
    records: TwoWriters, monkeypatch: pytest.MonkeyPatch
) -> None:
    stopped: list[str] = []

    def stop(_tenant: str, who: str, _reason: str) -> int:
        stopped.append(who)
        return 1

    registry = SimpleNamespace(revoke_caller=stop)
    monkeypatch.setattr("arbora.api.ops.identity.CALLER_REVOCATIONS", registry)
    answer = records._answer

    def answered(held: Any, method: str, params: Any) -> Any:
        if method != "CompareAndSetNodeFields":
            return answer(held, method, params)
        return records.changed.append(params["node_id"])

    monkeypatch.setattr(records, "_answer", answered)
    records.add(records.own, "usr:bob", "forged")
    records.add(records.own, "usr:root", "mine")
    scopes = frozenset({"identity:admin", "node:read"})
    admin = context(caller("usr:root", scopes=scopes))

    def revoke(session_id: str) -> Any:
        params = {"session_id": session_id, "reason": "operator_revoked"}
        return asyncio.run(handle_sessions_revoke(admin, params, OP))

    with pytest.raises(OperationRefused) as refused:
        revoke("forged")
    assert refused.value.code == "SESSION_NOT_OWNED"
    assert (stopped, records.changed) == ([], [])
    assert revoke("mine")["value"]["leases_stopped"] == 1
    assert stopped == ["usr:root"]
