"""Real SDK/subprocess transport tests; model and authority are synthetic."""

import asyncio
import os
import sys
from pathlib import Path

import acp
import pytest
from acp import schema

pytestmark = pytest.mark.spec("ARBORA-ACP-R001.9.1")


class Client:
    def __init__(self):
        self.updates = []
        self.updated = asyncio.Event()
        self.reads = []
        self.writes = []
        self.permission_requests = []
        self.waiting = asyncio.Event()
        self.read_started = asyncio.Event()
        self.block_reads = False

    async def session_update(self, session_id, update, **kwargs):
        self.updates.append(update)
        self.updated.set()
        if getattr(getattr(update, "content", None), "text", None) == "waiting":
            self.waiting.set()

    async def request_permission(self, options, session_id, tool_call, **kwargs):
        self.permission_requests.append(tool_call.title)
        return schema.RequestPermissionResponse(
            outcome=schema.DeniedOutcome(outcome="cancelled")
        )

    async def write_text_file(self, content, path, session_id, **kwargs):
        self.writes.append(path)

    async def wait_for_text(self, expected: str) -> None:
        # SDK notification callbacks may finish after the prompt response.
        # Wait for the exact observable text, without weakening its assertion.
        async with asyncio.timeout(3):
            while True:
                self.updated.clear()
                text = "".join(
                    update.content.text
                    for update in self.updates
                    if update.session_update == "agent_message_chunk"
                )
                if text == expected:
                    return
                await self.updated.wait()

    async def read_text_file(self, session_id, path, **kwargs):
        self.reads.append(path)
        self.read_started.set()
        if self.block_reads:
            await asyncio.Event().wait()
        return schema.ReadTextFileResponse(content=Path(path).read_text())


@pytest.fixture
async def connected(tmp_path, request):
    client = Client()
    (tmp_path / "test.txt").write_text("client file text")
    script = Path(__file__).parent / "fixtures/stdio_host.py"
    async with acp.spawn_agent_process(
        client,
        sys.executable,
        str(script),
        str(tmp_path),
        str(getattr(request, "param", 4096)),
        env=dict(os.environ),
    ) as (connection, process):
        async with asyncio.timeout(10):
            initialized = await connection.initialize(
                protocol_version=1,
                client_capabilities=schema.ClientCapabilities(
                    fs=schema.FileSystemCapabilities(
                        read_text_file=True, write_text_file=True
                    ),
                ),
            )
        assert not initialized.agent_capabilities.load_session
        yield client, connection, str(tmp_path)


async def test_real_stdio_streams_au_text_and_reads_client(connected):
    client, conn, root = connected
    session = await conn.new_session(cwd=root, mcp_servers=[])
    result = await conn.prompt(
        session_id=session.session_id, prompt=[acp.text_block("hello")]
    )
    assert result.stop_reason == "end_turn"
    await client.wait_for_text("hello client")
    assert (
        "".join(
            u.content.text
            for u in client.updates
            if u.session_update == "agent_message_chunk"
        )
        == "hello client"
    )
    client.updates.clear()
    result = await conn.prompt(
        session_id=session.session_id, prompt=[acp.text_block("read")]
    )
    assert result.stop_reason == "end_turn"
    await client.wait_for_text("client file text")
    assert client.reads == [str(Path(root) / "test.txt")]
    assert (
        "".join(
            u.content.text
            for u in client.updates
            if u.session_update == "agent_message_chunk"
        )
        == "client file text"
    )


async def test_real_stdio_cancel_stops_run_then_accepts_new_prompt(connected):
    client, conn, root = connected
    session = await conn.new_session(cwd=root, mcp_servers=[])
    pending = asyncio.create_task(
        conn.prompt(session_id=session.session_id, prompt=[acp.text_block("wait")])
    )
    await asyncio.wait_for(client.waiting.wait(), 3)
    await conn.cancel(session_id=session.session_id)
    result = await asyncio.wait_for(pending, 3)
    assert result.stop_reason == "cancelled"
    result = await conn.prompt(
        session_id=session.session_id, prompt=[acp.text_block("hello")]
    )
    assert result.stop_reason == "end_turn"


async def test_real_stdio_refuses_effects_recovery_and_unknown_session(connected):
    client, conn, root = connected
    with pytest.raises(acp.RequestError):
        await conn.new_session(cwd="/untrusted", mcp_servers=[])
    session = await conn.new_session(cwd=root, mcp_servers=[])
    await conn.prompt(session_id=session.session_id, prompt=[acp.text_block("write")])
    text = "".join(
        u.content.text
        for u in client.updates
        if u.session_update == "agent_message_chunk"
    )
    # A write is asked of the client once; a declined answer refuses it and
    # nothing is written. The question starts from the present text of the file.
    assert "permission_denied" in text
    assert client.permission_requests == ["Permission: fs/write_text_file"]
    assert not client.writes and client.reads == [str(Path(root) / "test.txt")]
    with pytest.raises(acp.RequestError):
        await conn.load_session(session_id=session.session_id, cwd=root, mcp_servers=[])
    with pytest.raises(acp.RequestError):
        await conn.prompt(session_id="unknown", prompt=[acp.text_block("hello")])


@pytest.fixture
def admitted_agent():
    from datetime import timedelta

    from meristem.graph import RunRequest

    from arbora.acp.adapter import HostedACPAgent
    from arbora.acp.session_policy import AcpSessionPolicy, PrincipalContext

    principal = [PrincipalContext("user", "tenant", frozenset({"kg:write"}))]
    calls = []

    def factory(identity, session_id, text):
        calls.append((identity, session_id, text))
        return RunRequest(task=text)

    agent = HostedACPAgent(
        lambda: principal[0],
        policy=AcpSessionPolicy(timedelta(minutes=5), timedelta(hours=1)),
        trusted_roots=frozenset({"/workspace"}),
        request_factory=factory,
        max_sessions=1,
        max_prompt_bytes=8,
    )
    agent.on_connect(Client())
    return agent, principal, calls


@pytest.mark.parametrize("change", ["principal", "tenant", "scope", "absent"])
async def test_changed_authority_never_reaches_request_factory(admitted_agent, change):
    from arbora.acp.session_policy import PrincipalContext

    agent, principal, calls = admitted_agent
    await agent.initialize(protocol_version=1)
    session = await agent.new_session(cwd="/workspace")
    principal[0] = {
        "principal": PrincipalContext("other", "tenant", frozenset({"kg:write"})),
        "tenant": PrincipalContext("user", "other", frozenset({"kg:write"})),
        "scope": PrincipalContext("user", "tenant", frozenset()),
        "absent": None,
    }[change]
    with pytest.raises(acp.RequestError) as caught:
        await agent.prompt(session.session_id, [acp.text_block("hello")])
    assert caught.value.data["reason"] in {"unauthenticated", "principal_mismatch"}
    assert not calls
    await agent.aclose()


async def test_session_and_prompt_bounds_fail_before_model(admitted_agent):
    agent, _, calls = admitted_agent
    with pytest.raises(acp.RequestError):
        await agent.new_session(cwd="/workspace")
    await agent.initialize(protocol_version=1)
    with pytest.raises(acp.RequestError):
        await agent.initialize(protocol_version=1)
    session = await agent.new_session(cwd="/workspace")
    with pytest.raises(acp.RequestError):
        await agent.new_session(cwd="/workspace")
    for prompt in [
        [],
        [acp.text_block("x" * 9)],
        [acp.image_block("AA==", "image/png")],
    ]:
        with pytest.raises(acp.RequestError):
            await agent.prompt(session.session_id, prompt)
    assert not calls
    await agent.close_session(session.session_id)
    await agent.new_session(cwd="/workspace")
    await agent.aclose()


async def test_missing_host_factory_fails_closed(admitted_agent):
    from datetime import timedelta

    from arbora.acp.adapter import HostedACPAgent
    from arbora.acp.session_policy import AcpSessionPolicy

    _, principal, _ = admitted_agent
    agent = HostedACPAgent(
        lambda: principal[0],
        policy=AcpSessionPolicy(timedelta(minutes=5), timedelta(hours=1)),
        trusted_roots=frozenset({"/workspace"}),
    )
    agent.on_connect(Client())
    await agent.initialize(protocol_version=1)
    with pytest.raises(acp.RequestError) as caught:
        await agent.new_session(cwd="/workspace")
    assert caught.value.data == {"reason": "chat_adapter_unavailable"}
    await agent.aclose()


async def test_real_stdio_refuses_path_escape_and_output_overflow(connected):
    client, conn, root = connected
    session = await conn.new_session(cwd=root, mcp_servers=[])
    await conn.prompt(session_id=session.session_id, prompt=[acp.text_block("escape")])
    text = "".join(
        u.content.text
        for u in client.updates
        if u.session_update == "agent_message_chunk"
    )
    assert "permission_denied" in text
    assert not client.reads
    client.updates.clear()
    with pytest.raises(acp.RequestError):
        await conn.prompt(
            session_id=session.session_id, prompt=[acp.text_block("large")]
        )
    assert sum(len(u.model_dump_json().encode()) for u in client.updates) <= 4096


async def test_expired_owner_can_cancel_and_close_without_reopening(
    admitted_agent, monkeypatch
):
    from datetime import UTC, datetime, timedelta

    from arbora.acp import session_policy

    moments = [datetime(2026, 1, 1, tzinfo=UTC)]

    class Clock:
        @staticmethod
        def now(tz):
            return moments[0]

    monkeypatch.setattr(session_policy, "datetime", Clock)
    agent, _, calls = admitted_agent
    await agent.initialize(protocol_version=1)
    session = await agent.new_session(cwd="/workspace")
    moments[0] += timedelta(hours=2)
    with pytest.raises(acp.RequestError):
        await agent.prompt(session.session_id, [acp.text_block("hello")])
    await agent.cancel(session.session_id)
    await agent.close_session(session.session_id)
    assert not calls
    await agent.aclose()


@pytest.mark.parametrize("connected", [700], indirect=True)
async def test_cancel_during_client_read_preserves_cancellation(connected):
    client, conn, root = connected
    client.block_reads = True
    session = await conn.new_session(cwd=root, mcp_servers=[])
    pending = asyncio.create_task(
        conn.prompt(session_id=session.session_id, prompt=[acp.text_block("read")])
    )
    await asyncio.wait_for(client.read_started.wait(), 3)
    await conn.cancel(session_id=session.session_id)
    result = await asyncio.wait_for(pending, 3)
    assert result.stop_reason == "cancelled"
    assert len(client.reads) == 1
    assert all(u.session_update != "agent_message_chunk" for u in client.updates)


async def test_oversized_preview_is_not_sent_and_cannot_write(connected):
    client, conn, root = connected
    session = await conn.new_session(cwd=root, mcp_servers=[])
    await conn.prompt(
        session_id=session.session_id, prompt=[acp.text_block("bigwrite")]
    )
    assert (client.permission_requests, client.writes) == ([], [])
    shown = repr(client.updates)
    assert ("ACP_TURN_BYTES" in shown, "xxx" in shown) == (True, False)
    assert (Path(root) / "test.txt").read_text() == "client file text"
    assert sum(len(u.model_dump_json().encode()) for u in client.updates) <= 4096


async def test_adapter_cannot_rebind_connection(admitted_agent):
    agent, _, _ = admitted_agent
    with pytest.raises(RuntimeError, match="cannot be rebound"):
        agent.on_connect(Client())
    await agent.initialize(protocol_version=1)
    await agent.aclose()
    with pytest.raises(RuntimeError, match="cannot be rebound"):
        agent.on_connect(Client())


async def test_real_stdio_completed_text_history_isolated_and_cancelled_turn_absent(
    connected,
):
    import json

    client, conn, root = connected
    first = await conn.new_session(cwd=root, mcp_servers=[])
    await conn.prompt(session_id=first.session_id, prompt=[acp.text_block("hello")])
    pending = asyncio.create_task(
        conn.prompt(session_id=first.session_id, prompt=[acp.text_block("wait")])
    )
    await asyncio.wait_for(client.waiting.wait(), 3)
    with pytest.raises(acp.RequestError):
        await conn.prompt(
            session_id=first.session_id, prompt=[acp.text_block("concurrent")]
        )
    await conn.cancel(session_id=first.session_id)
    assert (await asyncio.wait_for(pending, 3)).stop_reason == "cancelled"
    client.updates.clear()
    await conn.prompt(session_id=first.session_id, prompt=[acp.text_block("history")])
    text = "".join(
        u.content.text
        for u in client.updates
        if u.session_update == "agent_message_chunk"
    )
    assert json.loads(text) == ["hello", "history"]
    client.updates.clear()
    other = await conn.new_session(cwd=root, mcp_servers=[])
    await conn.prompt(session_id=other.session_id, prompt=[acp.text_block("history")])
    text = "".join(
        u.content.text
        for u in client.updates
        if u.session_update == "agent_message_chunk"
    )
    assert json.loads(text) == ["history"]


@pytest.mark.parametrize("when", ["stream", "completion"])
async def test_authority_loss_stops_updates_and_completion(when):
    from datetime import timedelta

    from meristem.graph import RunPlan, RunRequest
    from meristem.host_ports import HostPorts
    from pydantic_ai.models.function import FunctionModel

    from arbora.acp.adapter import HostedACPAgent
    from arbora.acp.session_policy import AcpSessionPolicy, PrincipalContext

    principal = [PrincipalContext("user", "tenant", frozenset({"kg:write"}))]
    gate = asyncio.Event()
    client = Client()
    commits = []

    async def model(messages, info):
        yield "waiting"
        await gate.wait()
        principal[0] = PrincipalContext("other", "tenant", frozenset({"kg:write"}))
        if when == "stream":
            yield "must not emit"

    async def completed(request, result):
        commits.append(result)

    plan = RunPlan(model=FunctionModel(stream_function=model), steps=("prompt",))
    ports = HostPorts(decide=lambda request: plan)
    agent = HostedACPAgent(
        lambda: principal[0],
        policy=AcpSessionPolicy(timedelta(minutes=5), timedelta(hours=1)),
        trusted_roots=frozenset({"/workspace"}),
        request_factory=lambda identity, session_id, text: RunRequest(
            task=text, ports=ports
        ),
        completed=completed,
    )
    agent.on_connect(client)
    try:
        await agent.initialize(protocol_version=1)
        session = await agent.new_session(cwd="/workspace")
        pending = asyncio.create_task(
            agent.prompt(session.session_id, [acp.text_block("prompt")])
        )
        await asyncio.wait_for(client.waiting.wait(), 3)
        gate.set()
        with pytest.raises(acp.RequestError):
            await pending
        assert not commits
        assert "".join(u.content.text for u in client.updates) == "waiting"
    finally:
        await agent.aclose()


async def test_completion_save_failure_never_acknowledges_success(connected):
    client, conn, root = connected
    session = await conn.new_session(cwd=root, mcp_servers=[])
    with pytest.raises(acp.RequestError) as failure:
        await conn.prompt(
            session_id=session.session_id, prompt=[acp.text_block("savefail")]
        )
    assert "private storage detail" not in str(failure.value)
    assert client.updates  # Streamed text is not a persisted completion receipt.


@pytest.mark.parametrize("whole_adapter", [False, True])
async def test_closing_session_cannot_admit_new_work(admitted_agent, whole_adapter):
    agent, _, calls = admitted_agent
    entered, release = asyncio.Event(), asyncio.Event()

    async def closing(session_id):
        entered.set()
        await release.wait()

    agent._closed = closing
    await agent.initialize(protocol_version=1)
    session = await agent.new_session(cwd="/workspace")
    pending = asyncio.create_task(
        agent.aclose() if whole_adapter else agent.close_session(session.session_id)
    )
    await asyncio.wait_for(entered.wait(), 3)
    try:
        with pytest.raises(acp.RequestError):
            await agent.prompt(session.session_id, [acp.text_block("hello")])
        if whole_adapter:
            with pytest.raises(acp.RequestError):
                await agent.new_session(cwd="/workspace")
        assert not calls
    finally:
        release.set()
        await pending
        await agent.aclose()


@pytest.fixture
async def changing(admitted_agent):
    """A session, and the moment in which another person takes the place of the first."""
    from arbora.acp.client_transport import ClientTransport
    from arbora.acp.run_updates import RunUpdates
    from arbora.acp.session_policy import PrincipalContext

    agent, principal, _ = admitted_agent
    files = schema.FileSystemCapabilities(read_text_file=True, write_text_file=True)
    await agent.initialize(
        protocol_version=1, client_capabilities=schema.ClientCapabilities(fs=files)
    )
    session = (await agent.new_session(cwd="/workspace")).session_id

    async def other_person(*args, **kwargs):
        principal[0] = PrincipalContext("other", "tenant", frozenset({"kg:write"}))
        yes = schema.AllowedOutcome(outcome="selected", option_id="allow_once")
        return schema.RequestPermissionResponse(outcome=yes)

    updates = RunUpdates(lambda u: agent._send_update(session, u), thinking=False)
    yield agent._client, updates, ClientTransport(agent, session, updates), other_person
    assert (agent._client.reads, agent._client.writes) == ([], [])
    await agent.aclose()


async def test_authority_rechecked_after_read_preview(changing):
    from pydantic_ai.messages import FunctionToolCallEvent, ToolCallPart

    client, updates, transport, other_person = changing
    client.session_update = other_person
    step = {"path": "test.txt"}
    await updates.observe(FunctionToolCallEvent(ToolCallPart("read_file", step)))
    with pytest.raises(acp.RequestError):
        await transport.call("fs/read_text_file", step)


async def test_authority_rechecked_after_the_answer_of_a_person(changing):
    client, _updates, transport, other_person = changing
    client.request_permission = other_person
    with pytest.raises(acp.RequestError):
        await transport.call(
            "fs/write_text_file", {"path": "test.txt", "content": "x", "oldText": None}
        )


async def test_real_stdio_close_refuses_subsequent_prompt(connected):
    _, conn, root = connected
    session = await conn.new_session(cwd=root)
    await conn.close_session(session_id=session.session_id)
    with pytest.raises(acp.RequestError):
        await conn.prompt(
            session_id=session.session_id, prompt=[acp.text_block("hello")]
        )
