"""An operation that failed before a change left arbora has a certain end (ARBORA-OPS-R918.90)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest
from medulla import EngineResponseError

from arbora.api.errors import EngineRefusal
from arbora.api.invoke.raised_refusals import settled_refusal, typed_refusal
from arbora.bound_client import BoundClaimsClient
from arbora.core.call_facts import call_facts
from arbora.core.connector_calls import mark_connector_call
from arbora.core.effect_left import (
    EngineRequestInvalid,
    change_left,
    changes_data,
    mark_change_left,
    watching,
)
from arbora.security.session import ScopeError

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.90")

_NO_RIGHT = ScopeError("the session lacks kg:write", "kg:write")
_WRONG = EngineRequestInvalid("AddNode", "unknown field `colour`, expected one of")


class _Client(BoundClaimsClient):
    """The served client with a wire of its own, which answers nothing."""

    def __init__(self) -> None:
        self.sent: list[str] = []


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> _Client:
    async def wire(self: Any, _payload: Any, *, method: str, **_asked: Any) -> None:
        self.sent.append(method)

    monkeypatch.setattr("medulla.client.MedullaClient._roundtrip", wire)
    return _Client()


@pytest.mark.parametrize(
    ("fault", "code", "details"),
    [
        (_NO_RIGHT, "SCOPE_REQUIRED", {"missing_scopes": ["kg:write"]}),
        (ExceptionGroup("in a task", [_NO_RIGHT]), "SCOPE_REQUIRED", None),
        (_WRONG, "INTERNAL", {}),
    ],
)
def test_before_a_change_left_the_end_is_named(
    fault: Exception, code: str, details: Any
) -> None:
    with watching():
        refused = settled_refusal(fault)
    assert refused is not None and refused.code == code
    assert details is None or dict(refused.details) == details


@pytest.mark.parametrize("fault", [_NO_RIGHT, _WRONG])
def test_after_a_change_left_the_same_fault_settles_nothing(fault: Exception) -> None:
    with watching():
        mark_change_left()
        assert settled_refusal(fault) is None
    # Without a watch nobody knows what was sent.
    assert settled_refusal(fault) is None


async def test_the_engine_client_counts_what_changes_data_and_not_what_reads(
    client: _Client,
) -> None:
    with watching():
        await client._roundtrip(b"", method="GetNodesByLabel", req_id=1)
        assert not change_left()
        await client._roundtrip(b"", method="AddNode", req_id=2)
        assert change_left()
    assert client.sent == ["GetNodesByLabel", "AddNode"]
    assert changes_data("a method that nobody knows")


async def test_what_a_task_or_a_thread_sent_counts_for_the_operation_around_it() -> (
    None
):
    async def inner() -> None:
        with watching():
            await asyncio.to_thread(mark_connector_call)

    with watching():
        await asyncio.create_task(inner())
        assert change_left()


async def test_a_request_that_the_client_can_not_build_is_never_sent(
    client: _Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def build(*_args: Any, **_asked: Any) -> Any:
        raise ValueError(
            "is not a valid engine request: missing field `hold_id` at line 1"
        )

    monkeypatch.setattr(
        "medulla.client.MedullaClient._send_payload_builder", lambda *_: build
    )
    with watching(), pytest.raises(EngineRequestInvalid) as refused:
        await client._send_payload_builder("ReleaseHold")()
    assert (refused.value.method, refused.value.field) == ("ReleaseHold", "hold_id")
    assert client.sent == []


@pytest.mark.spec("ARBORA-OPS-R918.91")
@pytest.mark.parametrize(
    ("detail", "said"),
    [("the row is locked", "the row is locked"), (None, "named no reason")],
)
def test_the_log_says_why_the_engine_refused_and_the_caller_reads_the_code(
    detail: str | None, said: str, caplog: pytest.LogCaptureFixture
) -> None:
    refusal = EngineRefusal("ACCESS_DENIED")
    refusal.__cause__ = EngineResponseError("ACCESS_DENIED", detail)
    with caplog.at_level(logging.WARNING), call_facts("teams.list"):
        answer = typed_refusal(refusal)
    assert answer.code == "ACCESS_DENIED" and "locked" not in str(answer)
    assert "refused teams.list with ACCESS_DENIED: " in caplog.text
    assert said in caplog.text
