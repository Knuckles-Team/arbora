"""What a caller sees when a run is refused: a sentence, never a server fault (ARBORA-OPS-R872)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from arbora import work_items
from arbora.a2a.agent_start import AgentStartRefused, AgentStarts
from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.api.ops import agents
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import RunOriginRegistry
from tests.a2a._door import answer_of, refusal_of
from tests.a2a.test_nonblocking_send import _headers, _send_body, _served_app
from tests.a2a.test_operation_bridge import session
from tests.test_agents_run_end_to_end import FakeEngine, engine  # noqa: F401

pytestmark = [
    pytest.mark.spec("ARBORA-OPS-R872"),
    pytest.mark.usefixtures("linked_subjects"),
]


def _denied(*_args: Any, **_kwargs: Any) -> Any:
    from medulla import EngineResponseError

    raise EngineResponseError("ACCESS_DENIED", "verified principal lacks access")


def _submit(monkeypatch: pytest.MonkeyPatch, answer: Any) -> None:
    monkeypatch.setattr(work_items, "submit_work_item_atomic", answer)
    WorkItemA2AAuthority(
        lambda: None, origins=RunOriginRegistry(), config=RuntimeConfig()
    )._submit(
        object(),
        task_id="t",
        session=session(frozenset()),
        owner_ref="o",
        description="d",
        metadata={},
    )


def test_a_person_the_engine_does_not_admit_reads_a_sentence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(AgentStartRefused) as refused:
        _submit(monkeypatch, _denied)
    assert refused.value.reason == "person_without_access"
    response = answer_of(refused.value)
    assert response is not None and response.status_code == 403
    error = json.loads(bytes(response.body))["error"]
    assert "Ask an administrator" in str(error["data"]["error"])
    assert "ACCESS_DENIED" not in json.dumps(error)


def test_another_engine_fault_is_not_called_a_missing_right(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from medulla import EngineResponseError

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise EngineResponseError("INTERNAL", "store fault")

    with pytest.raises(EngineResponseError):
        _submit(monkeypatch, broken)


@pytest.mark.parametrize("method", ["message/send", "message/stream"])
@pytest.mark.parametrize(
    ("key", "status", "reason"),
    [
        # Only arbora writes the resolved identity.
        ("workflow_identity", 403, "workflow_not_here"),
        # A name goes to the registry of workflows, as at every door; here is none.
        ("workflow_id", 503, "workflow_host_is_not_composed"),
    ],
)
def test_a_workflow_that_nothing_resolves_starts_nothing(
    engine: FakeEngine,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    key: str,
    status: int,
    reason: str,
) -> None:
    app = _served_app(monkeypatch, 0.0, engine)
    body = _send_body(None)
    body["method"] = method
    body["params"]["message"]["metadata"][key] = "nightly"

    async def post() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://served"
        ) as client:
            return await client.post("/a2a", headers=_headers("workflow-1"), json=body)

    response = asyncio.run(post())
    assert response.status_code == status
    assert refusal_of(response)["details"]["reason"] == reason
    assert engine.work_items.outcomes == []


def test_an_agent_that_is_being_set_up_says_at_the_a2a_door_when_to_come_again() -> (
    None
):
    from arbora.a2a.agent_start import AgentStartRefused

    answer = answer_of(AgentStartRefused("agent_being_set_up"))
    said = refusal_of(answer)["details"]
    assert (answer.status_code, answer.headers["Retry-After"]) == (503, "1")
    assert (said["reason"], said["retry_after_s"]) == ("agent_being_set_up", 1)
    assert "Try again in a moment" in said["next_step"]
    denied = answer_of(AgentStartRefused("agent_removed"))
    assert denied.status_code == 403 and "Retry-After" not in denied.headers


@pytest.mark.spec("ARBORA-OPS-R009.13")
@pytest.mark.parametrize(
    ("reason", "seconds"),
    [
        ("agent_being_set_up", 1),
        ("agent_check_unavailable", 5),
        ("agent_set_up_fails", 300),
        ("arbora_may_not_ask", None),
        ("agent_removed", None),
    ],
)
def test_a_refusal_with_seconds_is_offered_for_a_repeat(
    reason: str, seconds: int | None
) -> None:
    from arbora.a2a.agent_start import AgentStartRefused
    from arbora.api.errors import to_envelope
    from arbora.api.http.refusal_headers import refusal_headers

    status, answer = to_envelope(
        AgentStartRefused(reason), op="agents.run", request_id="r", registry_digest="d"
    )
    error = answer["error"]
    assert error["details"].get("retry_after_s") == seconds
    assert error["retryable"] is (seconds is not None)
    header = refusal_headers(status, answer).get("Retry-After")
    assert header == (None if seconds is None else str(seconds))


async def test_agents_run_takes_no_workflow_identity_from_a_caller() -> None:
    message = {"metadata": {"workflow_identity": {"workflow_id": "nightly"}}}
    with pytest.raises(AgentStartRefused) as refused:
        await agents.admit_workflow(SimpleNamespace(), message)
    assert refused.value.reason == "workflow_not_here"


def test_the_failed_task_of_a_refused_run_names_the_reason(
    engine: FakeEngine,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The agent is retired between the admission and the run."""
    app = _served_app(monkeypatch, 0.0, engine)
    admitted = AgentStarts.check

    async def check(self: Any, name: str, tenant: str, **options: Any) -> Any:
        if options.get("admitted"):
            raise AgentStartRefused("agent_removed")
        return await admitted(self, name, tenant, **options)

    monkeypatch.setattr(AgentStarts, "check", check)

    async def post() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://served"
        ) as client:
            return await client.post(
                "/a2a", headers=_headers("retired-1"), json=_send_body(None)
            )

    task = asyncio.run(post()).json()["result"]
    assert task["status"]["state"] == "failed"
    assert '"errorCode": "agent_removed"' in json.dumps(task)


def _authority_with_process(
    monkeypatch: pytest.MonkeyPatch, process: str = "arbora-process"
) -> tuple[Any, list[str]]:
    """An authority whose engine and library record every call that reaches them."""
    reached: list[str] = []

    async def send(method: str, *_rest: Any) -> None:
        reached.append(method)

    monkeypatch.setattr(
        work_items,
        "submit_work_item_atomic",
        lambda *_a, **_k: reached.append("submit"),
    )
    monkeypatch.setattr(
        work_items, "get_work_item", lambda *_a, **_k: reached.append("get")
    )
    authority = WorkItemA2AAuthority(
        lambda: object(), origins=RunOriginRegistry(), config=RuntimeConfig()
    )
    authority.agents = AgentStarts(send, lambda: process)
    return authority, reached


@pytest.mark.parametrize(
    ("process", "reason", "said"),
    [
        ("arbora-process", "person_runs_not_available", "Nothing was started"),
        ("", "agent_check_unavailable", "was not started"),
    ],
)
@pytest.mark.parametrize("door", ["start", "continue"])
async def test_a_person_is_refused_before_anything_is_written(
    monkeypatch: pytest.MonkeyPatch, door: str, process: str, reason: str, said: str
) -> None:
    from arbora.api.domain.a2a.models import A2AMessage, A2ATextPart
    from arbora.security.session import use_session

    authority, reached = _authority_with_process(monkeypatch, process)
    message = A2AMessage(role="user", parts=[A2ATextPart(text="hello")], message_id="m")
    with use_session(session(frozenset({"kg:read", "kg:write"}))):
        with pytest.raises(AgentStartRefused) as refused:
            if door == "start":
                await authority.dispatch(
                    message=message,
                    idempotency_key="k",
                    decision=SimpleNamespace(agent_name="arbora"),
                )
            else:
                await authority.admit_continuation(
                    conversation_target="t",
                    history_revision=1,
                    content="hello",
                    idempotency_key="k",
                )
    assert refused.value.reason == reason
    assert said in refused.value.text
    assert reached == []


async def test_the_process_works_on_its_own_runs() -> None:
    async def send(*_args: Any) -> None:
        raise AssertionError("no question to the engine")

    await AgentStarts(send, lambda: "arbora-process").require_worker("arbora-process")


@pytest.mark.parametrize(
    ("answer", "reason"),
    [(False, "person_runs_not_available"), (OSError(), "agent_check_unavailable")],
)
async def test_only_the_engine_opens_agent_runs_to_a_person(
    answer: Any, reason: str
) -> None:
    async def send(*_args: Any) -> None:
        raise AssertionError("no question to the library")

    def works() -> bool:
        if isinstance(answer, Exception):
            raise answer
        return bool(answer)

    starts = AgentStarts(send, lambda: "arbora-process")
    await starts.require_worker("bea", SimpleNamespace(works_for_caller=lambda: True))
    with pytest.raises(AgentStartRefused) as refused:
        await starts.require_worker("bea", SimpleNamespace(works_for_caller=works))
    assert refused.value.reason == reason
