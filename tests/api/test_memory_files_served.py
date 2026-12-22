"""Versioned memory files served over HTTP against a fake engine (ARBORA-OPS-R024.4)."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops.memory_files import (
    MemoryFilesSave,
    digest_matches,
    own_document,
    own_prefix,
    sync_outcome,
)
from arbora.observability.state import SubsystemWindows
from tests import test_served_operation_api as served_api
from tests.test_served_operation_api import (  # noqa: F401
    FakeClient,
    _call,
    _value,
    served,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R024.4")


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class _Snapshots:
    """The engine's three memory snapshot methods over one dict."""

    def __init__(self) -> None:
        self.docs: dict[str, list[dict[str, Any]]] = {}
        self.retained: dict[str, list[dict[str, Any]]] = {}
        self.calls: list[tuple[str, Any, Any]] = []

    def head(self, doc: str, text: str, revision: int, parent: int | None) -> dict:
        return {
            "doc_id": doc,
            "revision": revision,
            "parent_revision": parent,
            "content_digest": _digest(text),
            "content_len": len(text.encode()),
            "graph_incarnation": "g1",
            "provenance": {
                "actor": "person:one",
                "policy_digest": "0" * 64,
                "request_id": "r",
            },
        }

    def read(self, params: Any) -> Any:
        doc = params["doc_id"]
        if "/denied/" in doc or doc not in self.docs:
            raise PermissionError("MEMSYNC_NOT_AVAILABLE")
        revisions = self.docs[doc]
        wanted = params.get("revision")
        row = revisions[-1] if wanted is None else revisions[wanted - 1]
        return {"content": row["text"], "head": row["head"]}

    def list(self, params: Any) -> Any:
        heads = [
            rows[-1]["head"]
            for doc, rows in sorted(self.docs.items())
            if doc.startswith(params["prefix"])
        ]
        return {"heads": heads[: params["limit"]], "next_cursor": None}

    def sync(self, params: Any) -> Any:
        request = params["request"]
        doc, action = request["doc_id"], request["action"]
        if "/denied/" in doc:
            return {"outcome": "refused", "code": "MEMSYNC_NOT_AVAILABLE"}
        rows = self.docs.setdefault(doc, [])
        if action["action"] == "submit":
            head_rev = len(rows) or None
            if action.get("expected_revision") != head_rev:
                revision = len(rows) + 1
                text = action["content"]
                self.retained.setdefault(doc, []).append(
                    {"text": text, "revision": revision}
                )
                return {
                    "outcome": "conflict_retained",
                    "candidate_revision": revision,
                    "head": rows[-1]["head"],
                }
            text = action["content"]
            head = self.head(doc, text, len(rows) + 1, head_rev)
            rows.append({"text": text, "head": head})
            return {"outcome": "accepted", "head": head}
        candidate = self.retained[doc].pop()
        if action["resolution"]["resolution"] == "take_candidate":
            head = self.head(doc, candidate["text"], len(rows) + 1, len(rows))
            rows.append({"text": candidate["text"], "head": head})
        return {"outcome": "resolved", "head": rows[-1]["head"]}


@pytest.fixture
def files(
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> Any:
    composed: list[Any] = []
    compose = served_api.compose_served_invocation

    def capture(**kwargs: Any) -> Any:
        composed.append(compose(**kwargs))
        return composed[-1]

    monkeypatch.setattr(served_api, "compose_served_invocation", capture)

    monkeypatch.setattr(
        served_api, "SCOPES", (*served_api.SCOPES, "memory:read", "memory:write")
    )
    app, client = request.getfixturevalue("served")
    snapshots = _Snapshots()
    original = FakeClient._send

    async def send(self: FakeClient, method: str, params: Any, graph: Any, **kw: Any):
        handlers = {
            "ReadMemorySnapshot": snapshots.read,
            "ListMemorySnapshots": snapshots.list,
            "SyncMemorySnapshot": snapshots.sync,
        }
        if method in handlers:
            snapshots.calls.append((method, params, kw.get("idempotency_key")))
            return handlers[method](params)
        return await original(self, method, params, graph, **kw)

    monkeypatch.setattr(FakeClient, "_send", send)
    return app, snapshots, composed


def _save(app: Any, doc: str, text: str, key: str, **extra: Any) -> Any:
    body = {"doc_id": doc, "content": text, "content_digest": _digest(text), **extra}
    return _call(app, "memory.files.save", body, **{"Idempotency-Key": key})


@pytest.mark.spec("ARBORA-OPS-R024.4.1")
def test_models_refuse_invalid_fields_and_digest_mismatch() -> None:
    with pytest.raises(ValueError):
        MemoryFilesSave(doc_id="d", content="x")  # no digest
    with pytest.raises(ValueError):
        MemoryFilesSave.model_validate(
            {"doc_id": "d", "content": "x", "content_digest": "nothex", "extra": 1}
        )
    assert digest_matches("x", _digest("x"))
    assert not digest_matches("x", _digest("y"))
    assert sync_outcome({"outcome": "refused", "code": "MEMSYNC_NOT_AVAILABLE"}) == {
        "outcome": "refused"
    }


@pytest.mark.spec("ARBORA-OPS-R024.4.2", "ARBORA-OPS-R024.4.3", "ARBORA-OPS-R024.4.6")
def test_complete_served_memory_file_journey(files: Any) -> None:
    app, snapshots, _ = files
    first = _value(_save(app, "notes/a", "one", "k1"))
    assert first["outcome"] == "accepted"
    assert first["head"]["revision"] == 1
    read = _value(_call(app, "memory.files.read", {"doc_id": "notes/a"}))
    assert read["content"] == "one"
    stale = _value(_save(app, "notes/a", "two", "k2"))
    assert stale["outcome"] == "conflict_retained"
    assert stale["head"]["revision"] == 1
    resolved = _value(
        _save_resolution(app, "notes/a", stale["candidate_revision"], "k3")
    )
    assert resolved["outcome"] == "resolved"
    listed = _value(_call(app, "memory.files.list", {"prefix": "notes/"}))
    assert [h["doc_id"] for h in listed["heads"]] == ["notes/a"]
    assert listed["next_cursor"] is None
    assert {read["head"]["doc_id"], stale["head"]["doc_id"]} == {"notes/a"}
    assert resolved["head"]["doc_id"] == "notes/a"
    saves = [c for c in snapshots.calls if c[0] == "SyncMemorySnapshot"]
    assert [c[2] for c in saves] == ["k1", "k2", "k3"]


def _save_resolution(app: Any, doc: str, candidate: int, key: str) -> Any:
    body = {
        "action": "resolve",
        "doc_id": doc,
        "candidate_revision": candidate,
        "expected_head_revision": 1,
        "resolution": "take_candidate",
    }
    return _call(app, "memory.files.save", body, **{"Idempotency-Key": key})


@pytest.mark.spec("ARBORA-OPS-R024.4.3")
def test_digest_mismatch_is_refused_before_dispatch(files: Any) -> None:
    app, snapshots, _ = files
    response = _call(
        app,
        "memory.files.save",
        {"doc_id": "d", "content": "x", "content_digest": _digest("y")},
        **{"Idempotency-Key": "k"},
    )
    assert response.status_code == 400
    assert snapshots.calls == []


@pytest.mark.spec("ARBORA-OPS-R024.4.5")
def test_a_denied_save_is_redacted_and_carries_no_head(files: Any) -> None:
    app, _, _ = files
    denied = _value(_save(app, "denied/x", "one", "k1"))
    assert denied == {"outcome": "refused"}


def _as(tenant: str, principal: str) -> Any:
    return SimpleNamespace(caller=SimpleNamespace(tenant=tenant, principal=principal))


# spec: ARBORA-OPS-R024.4.4
@pytest.mark.spec("ARBORA-OPS-R024.4.4")
def test_two_people_never_meet_at_one_document_name() -> None:
    names = {
        own_document(_as(tenant, person), "notes/x")
        for tenant, person in (
            ("acme", "usr:1"),
            ("acme", "usr:2"),
            ("other", "usr:1"),
            ("acm", "eusr:1"),
        )
    }
    assert len(names) == 4
    assert own_prefix(_as("acme", "usr:1")) == own_prefix(_as("acme", "usr:1"))


# spec: ARBORA-OPS-R024.4.4
@pytest.mark.spec("ARBORA-OPS-R024.4.4")
def test_every_request_carries_the_name_of_the_caller(files: Any) -> None:
    app, snapshots, _ = files
    foreign = own_document(_as("acme", "usr:somebody-else"), "notes/a")
    snapshots.docs[foreign] = [
        {"text": "theirs", "head": snapshots.head(foreign, "theirs", 1, None)}
    ]
    assert _value(_save(app, "notes/a", "mine", "k1"))["outcome"] == "accepted"
    read = _value(_call(app, "memory.files.read", {"doc_id": "notes/a"}))
    assert read["content"] == "mine"
    listed = _value(_call(app, "memory.files.list", {}))
    assert [head["doc_id"] for head in listed["heads"]] == ["notes/a"]
    assert _call(app, "memory.files.read", {"doc_id": foreign}).status_code >= 400
    assert snapshots.docs[foreign][-1]["text"] == "theirs"


# spec: ARBORA-OPS-R024.4.4
@pytest.mark.spec("ARBORA-OPS-R024.4.4")
@pytest.mark.parametrize(
    "doc", ["../escape", "/abs", "a//b", "a/./b", "a/../../b", "a\x00b"]
)
def test_a_name_that_leaves_the_own_part_is_refused_before_any_engine_call(
    files: Any, doc: str
) -> None:
    app, snapshots, _ = files
    assert _save(app, doc, "x", "k1").status_code == 400
    assert _call(app, "memory.files.read", {"doc_id": doc}).status_code == 400
    assert snapshots.calls == []


# spec: ARBORA-OPS-R024.4.4
@pytest.mark.spec("ARBORA-OPS-R024.4.4")
def test_a_save_writes_no_file(files: Any, monkeypatch, tmp_path) -> None:
    app, _, _ = files
    root = tmp_path / "memory-files"
    root.mkdir()
    monkeypatch.setenv("MEMORY_FILES_ROOT", str(root))
    saved = _value(_save(app, "notes/a", "one", "k1"))
    assert saved["outcome"] == "accepted"
    assert "materialized" not in saved
    assert list(root.iterdir()) == []


@pytest.mark.spec("ARBORA-OPS-R024.4.6")
@pytest.mark.asyncio
async def test_the_journey_over_mcp(files: Any) -> None:
    from starlette.requests import Request

    from arbora.api.invoke import invoke
    from arbora.api.mcp.verbs import MCPProjection, dispatch_verb
    from arbora.api.policy import PolicyGate

    _app, snapshots, composed = files
    invocation = composed[0]
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "query_string": b"",
        "headers": [(b"authorization", b"Bearer fixture-verified")],
    }
    caller = await invocation.authenticator.authenticate(Request(scope))
    projection = MCPProjection(
        registry=invocation.services.registry,
        services=invocation.services,
        resolver=SimpleNamespace(scope_ref=lambda *a, **k: "scope"),
        caller_for_request=lambda: caller,
        policy_gate=PolicyGate(mode="none"),
        invoke=invoke,
        windows=SubsystemWindows(),
    )
    body = {"doc_id": "notes/m", "content": "one", "content_digest": _digest("one")}
    saved = await dispatch_verb(
        "act",
        projection,
        op="memory.files.save",
        params=body,
        idempotency_key="m1",
    )
    assert saved["ok"] is True, saved
    assert saved["result"]["value"]["outcome"] == "accepted"
    read = await dispatch_verb(
        "ask", projection, op="memory.files.read", params={"doc_id": "notes/m"}
    )
    assert read["result"]["value"]["content"] == "one"
    listed = await dispatch_verb(
        "ask", projection, op="memory.files.list", params={"prefix": "notes/"}
    )
    (head,) = listed["result"]["value"]["heads"]
    assert head["doc_id"] == "notes/m"
    assert [call[0] for call in snapshots.calls].count("SyncMemorySnapshot") == 1
