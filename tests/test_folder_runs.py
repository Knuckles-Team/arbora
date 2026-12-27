"""The client side of a folder run reaches one run and nothing else (ARBORA-ACP-R001.11.3)."""

from __future__ import annotations

import dataclasses
import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora import agent_runs
from arbora.api.contracts.agent_control_contracts import AgentExecutionRequest
from arbora.builtin_agents.catalog import FOLDER_TOOLS
from arbora.core.settings import RuntimeConfig
from arbora.folder_runs import FOLDER_KEY, SESSION_KEY, FolderNeeded
from arbora.run_origin import RunOriginRegistry
from arbora.security.session import use_session
from tests._checked_agent import checked_agent
from tests.acp.test_native_observer import Executor, identity

pytestmark = pytest.mark.spec("ARBORA-ACP-R001.11.3")


class Side:
    """A client side that says which run asked for it."""

    session, label, after_secrets = "s1", "/work", False

    def __init__(self) -> None:
        self.runs: list[str] = []

    def __repr__(self) -> str:
        return "the side of a person"

    def bound(self, request: Any, plan: Any) -> Any:
        self.runs.append(request.run_id)
        return dataclasses.replace(plan, tool_names=(), instructions="bound")


def scope(session: Any, run_id: str, **host: Any) -> Any:
    claim = {
        "claimed": True,
        "tenant": session.tenant,
        "lease_holder_ref": "test-worker",
        "lease_epoch": 1,
        "fencing_token": 1,
    }
    return agent_runs.native_run_scope(
        run_id=run_id,
        task_id=f"task:{run_id}",
        context_id=f"context:{run_id}",
        work_item_id=f"work:{run_id}",
        session=session,
        claim=claim,
        definition=checked_agent("folder-coder", FOLDER_TOOLS),
        **host,
    )


def asked(run_id: str) -> Any:
    return AgentExecutionRequest(
        agent_name="folder-coder",
        task="fix it",
        run_id=run_id,
        allowed_tools=FOLDER_TOOLS,
    )


def decided(run_id: str, models: Any) -> Any:
    from meristem.graph import RunRequest

    config = RuntimeConfig()
    config.model_registry_path = models
    request = RunRequest(task="fix it", run_id=run_id, allowed_tools=FOLDER_TOOLS)
    return agent_runs.decide_run(request, config=config)


@pytest.fixture
def models(tmp_path) -> str:
    kept = tmp_path / "models.json"
    named = {"m": {"base_url": "http://127.0.0.1:9"}}
    kept.write_text(json.dumps({"default": "m", "models": named}))
    return str(kept)


class Deciding(Executor):
    """Decides the plan of a run in the place where the harness does."""

    def __init__(self, models: str) -> None:
        super().__init__()
        self.models = models
        self.plans: dict[str, Any] = {}

    async def execute_agent(self, request, *, session, stream_observer=None):
        self.plans[request.run_id] = decided(request.run_id, self.models)
        return await super().execute_agent(
            request, session=session, stream_observer=stream_observer
        )


def ported(executor: Any) -> Any:
    return agent_runs.AgentRunPort(
        executor, origins=RunOriginRegistry(), config=RuntimeConfig()
    )


async def test_the_watched_run_has_the_client_side_and_is_streamed_without_a_plan(
    models,
):
    executor, session, side, seen = Deciding(models), identity("ann"), Side(), []

    async def observe(event):
        seen.append(event)

    # A host with stored plans: a folder run works with its model alone and shows its text.
    host = SimpleNamespace(task_plan_config=object())
    with (
        use_session(session),
        agent_runs.native_stream_scope(session, observe, client=side),
        scope(session, "run", hosted_invocation=host, owner_graph="g"),
    ):
        await ported(executor).execute_agent(asked("run"), session=session)
    assert executor.plans["run"].instructions == "bound"
    assert side.runs == ["run"] and seen == [{"private": "run"}]


async def test_a_run_below_and_a_run_begun_again_have_no_client_side(models):
    executor, session, side = Deciding(models), identity("ann"), Side()
    port = ported(executor)

    async def observe(event):
        pass

    with (
        use_session(session),
        agent_runs.native_stream_scope(session, observe, client=side),
        scope(session, "run"),
    ):
        await port.execute_agent(asked("run"), session=session)
        with scope(session, "below"), pytest.raises(FolderNeeded):
            await port.execute_agent(asked("below"), session=session)
    # After a restart nobody watches: the run does not begin anew on the server.
    with use_session(session), scope(session, "run"), pytest.raises(FolderNeeded):
        await port.execute_agent(asked("run"), session=session)
    assert side.runs == ["run"]


def test_the_item_of_a_folder_run_names_its_session_and_label_and_no_other_run():
    """Only the host's scope says them; the words of a message change nothing."""
    from arbora.a2a.authority import WorkItemA2AAuthority
    from arbora.a2a.routing import A2ARouteDecision
    from arbora.api.domain.a2a.models import A2AMessage

    session = identity("ann")
    said = {SESSION_KEY: "forged", FOLDER_KEY: "/forged", "folder": "/forged"}
    message = A2AMessage.model_validate(
        {
            "role": "user",
            "messageId": "m",
            "parts": [{"kind": "text", "text": "hi"}],
            "metadata": said,
        }
    )

    def kept() -> dict[str, Any]:
        return WorkItemA2AAuthority._metadata(
            message=message,
            context_id="c",
            owner_ref="o",
            request_digest="d",
            decision=A2ARouteDecision(agent_name="a", selection_mode="named"),
        )

    receipt = agent_runs.NativeRunAdmission("task", "run", "c", "work")
    assert "forged" not in str(kept())
    with (
        use_session(session),
        agent_runs.native_stream_scope(session, None, client=Side()),
    ):
        first = kept()
        agent_runs.notify_native_admission(session, receipt)
        below = kept()
    assert (first[SESSION_KEY], first[FOLDER_KEY]) == ("s1", "/work")
    assert "the side of a person" not in str(first)
    assert SESSION_KEY not in below and FOLDER_KEY not in below


def test_nothing_outside_the_host_can_name_a_client_side():
    from arbora.agent_runs import NativeRunAdmission, NativeRunContext
    from arbora.api.ops.agents import AgentRunParams

    carried = (AgentRunParams, AgentExecutionRequest)
    named = {name for model in carried for name in model.model_fields}
    for kept in (NativeRunAdmission, NativeRunContext):
        named |= {field.name for field in dataclasses.fields(kept)}
    assert not {name for name in named if "client" in name}
    assert "the side of a person" not in repr(
        agent_runs._NativeStreamScope(identity("ann"), None, client=Side())
    )
