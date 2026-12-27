"""A person chooses the model of a run among those that they may use (ARBORA-A2A-R016.6)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from arbora.a2a.agent_start import AgentStarts, as_recorded
from arbora.a2a.model_choice import MODEL_KEY, ModelNotAvailable, chosen_model
from arbora.a2a.service import A2AService
from arbora.agent_runs import load_model_library
from arbora.api.domain.a2a.models import A2ARouteDecision
from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.a2a_errors import A2ADenied, A2AInvalid
from arbora.core.run_end import RunEnd, RunEnded
from arbora.core.settings import RuntimeConfig
from arbora.core.tree_budget import TreeBudget
from arbora.security.actor_context import ActorType
from tests._checked_agent import checked_agent
from tests.a2a._door import door
from tests.a2a._model_registry import ADDRESS, KEY, registry, session_of

pytestmark = pytest.mark.spec("ARBORA-A2A-R016.6")

ANN = session_of("usr:ann", "tester")
BOB = session_of("usr:bob")


@pytest.mark.parametrize("name", ["plain", "dear", "for-role", "for-ann"])
def test_a_person_takes_a_model_that_is_open_to_them(monkeypatch, name) -> None:
    assert chosen_model(name, ANN, registry(monkeypatch), None) == name


@pytest.mark.parametrize("name", ["for-ann", "for-role", "no-such-model"])
def test_a_refusal_names_what_this_person_may_use_and_nothing_else(
    monkeypatch, name
) -> None:
    """A forbidden name and an unknown one get the same answer."""
    with pytest.raises(ModelNotAvailable) as refused:
        chosen_model(name, BOB, registry(monkeypatch), None)
    assert refused.value.code == "INVALID_ARGUMENT"
    assert refused.value.details() == {
        "field": "message.metadata.arboraModelProfile",
        "reason": "model_not_available",
        "allowed": ["dear", "plain"],
    }


@pytest.mark.parametrize("name", [None, "", " ", "x" * 513, 1, True, {}])
def test_what_is_no_name_is_refused(monkeypatch, name) -> None:
    with pytest.raises(A2AInvalid, match="model_profile_invalid"):
        chosen_model(name, ANN, registry(monkeypatch), None)


def test_only_a_person_chooses(monkeypatch) -> None:
    from arbora.security.run_tool_subset import bind_run_tool_subset

    config = registry(monkeypatch)
    service = session_of("svc:one", kind=ActorType.AUTOMATED_SERVICE)
    for session in (None, service):
        with pytest.raises(A2ADenied, match="model_only_by_a_person"):
            chosen_model("plain", session, config, None)
    with bind_run_tool_subset((), "work:one"), pytest.raises(A2ADenied):
        chosen_model("plain", ANN, config, None)


def test_a_limit_of_the_cost_needs_the_price_of_the_chosen_model(monkeypatch) -> None:
    config, budget = registry(monkeypatch), TreeBudget(cost=1)
    assert chosen_model("dear", ANN, config, budget) == "dear"
    with pytest.raises(OperationRefused) as refused:
        chosen_model("plain", ANN, config, budget)
    assert "the model has no price" in str(refused.value.details)


def test_a_list_of_readers_that_means_nothing_stops_the_start(monkeypatch) -> None:
    monkeypatch.setenv(KEY, "for-this-test")
    for readers in ([], "everybody", ["ann"], [1]):
        config = registry(monkeypatch, {"id": "odd", "readers": readers})
        with pytest.raises(ValueError):
            load_model_library(config)


def _service(config: RuntimeConfig, authority: Any) -> A2AService:
    decision = A2ARouteDecision(agent_name="arbora", selection_mode="default-agent")
    router = Mock(route=AsyncMock(return_value=decision))
    return A2AService(authority=authority, router=router, config=config)


def _message(**metadata: Any) -> dict[str, Any]:
    said = [{"kind": "text", "text": "hello"}]
    return {
        "role": "user",
        "messageId": "one",
        "parts": said,
        "metadata": metadata,
    }


async def test_the_choice_goes_with_the_run_and_without_one_nothing_does(
    monkeypatch,
) -> None:
    monkeypatch.setattr("arbora.a2a.service.current_session", lambda: ANN)
    authority = Mock(dispatch=AsyncMock(return_value="task"), choice=None)
    service = _service(registry(monkeypatch), authority)
    for metadata in ({"arboraModelProfile": "for-ann"}, {}):
        await service.send_message(message=_message(**metadata), idempotency_key="k")
    chosen, plain = (call.kwargs for call in authority.dispatch.await_args_list)
    assert chosen["model"] == "for-ann" and "model" not in plain


@pytest.mark.parametrize("name", [None, True, "", "no-such-model"])
def test_a_refused_choice_starts_nothing_over_http(monkeypatch, name) -> None:
    monkeypatch.setattr("arbora.a2a.service.current_session", lambda: BOB)
    authority = Mock(dispatch=AsyncMock(), agents=AgentStarts())
    service = _service(registry(monkeypatch), authority)
    params = {"message": _message(arboraModelProfile=name)}
    call = {"jsonrpc": "2.0", "id": 1, "method": "message/send", "params": params}
    headers = {"Authorization": "Bearer verified", "Idempotency-Key": "once"}
    with TestClient(door(service)) as client:
        response = client.post("/a2a", headers=headers, json=call)
    assert response.status_code == 400 and "result" not in response.json()
    assert ("plain" in response.text) is (name == "no-such-model")
    assert ADDRESS not in response.text and KEY not in response.text
    service.router.route.assert_not_called()  # type: ignore[attr-defined]
    authority.dispatch.assert_not_called()


def _model_of_a_run(config: RuntimeConfig, model: str) -> str:
    from meristem.graph import RunRequest

    from arbora import agent_runs
    from tests.test_native_run_scope import scope

    checked = checked_agent("arbora", ())
    recorded = as_recorded(checked, {MODEL_KEY: model} if model else {})
    with scope(definition=recorded):
        request = RunRequest(task="hello", run_id="run")
        return agent_runs.decide_run(request, config=config).model


def test_the_run_works_with_the_recorded_choice_and_another_one_with_the_default(
    monkeypatch,
) -> None:
    """A run that is taken up again reads the same record; a run below has its own."""
    config = registry(monkeypatch)
    assert _model_of_a_run(config, "for-ann") == "for-ann"
    assert _model_of_a_run(config, "") == "plain"


def test_a_chosen_model_that_is_gone_ends_the_run_and_nothing_takes_its_place(
    monkeypatch,
) -> None:
    with pytest.raises(RunEnded) as ended:
        _model_of_a_run(registry(monkeypatch), "taken-away")
    assert (ended.value.reason, ended.value.state) == (RunEnd.MODEL_GONE, "failed")


def test_the_record_of_the_run_shows_the_choice() -> None:
    from arbora.a2a.task_projection import _made_of

    assert _made_of({MODEL_KEY: "for-ann"}) == {"model": "for-ann"}
    assert _made_of({}) == {}
