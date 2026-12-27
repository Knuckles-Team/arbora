"""One question for one effect, and what the client may be asked (ARBORA-ACP-R001.10)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import acp
import pytest
from acp import schema
from meristem.graph import RunRequest
from meristem.host_ports import ClientCapabilityRefused
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
)

from arbora.access.call_words import Declared
from arbora.acp import session_policy
from arbora.acp.adapter import HostedACPAgent
from arbora.acp.client_transport import ClientTransport
from arbora.acp.effects import Effect
from arbora.acp.limits import AcpLimits
from arbora.acp.run_failure import run_failure
from arbora.acp.run_updates import RunUpdates
from arbora.acp.session_policy import AcpSessionPolicy, PrincipalContext
from arbora.core.call_secrets import call_secrets, current_secrets

PERSON = PrincipalContext("ann", "tenant", frozenset({"kg:write"}))
WRITE, CREATE = "fs/write_text_file", "terminal/create"


class Person:
    """A client whose person gives the prepared answers, one for each question."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.questions: list[tuple[Any, list[Any], dict[str, Any]]] = []
        self.done: list[tuple[str, Any]] = []
        self.updates: list[Any] = []
        self.refuse: acp.RequestError | None = None

    async def request_permission(self, session_id, options, tool_call, arbora):
        self.questions.append((tool_call, options, arbora))
        answer = self.answers.pop(0)
        chosen = schema.AllowedOutcome(outcome="selected", option_id=answer)
        return schema.RequestPermissionResponse(outcome=chosen)

    async def session_update(self, session_id, update):
        self.updates.append(update)

    async def write_text_file(self, content, path, session_id, arbora):
        if self.refuse is not None:
            raise self.refuse
        self.done.append((path, arbora["base"]))

    async def create_terminal(self, session_id, command, **sent):
        self.done.append((command, sent["cwd"]))
        return schema.CreateTerminalResponse(terminal_id="t1")

    async def terminal_output(self, session_id, terminal_id):
        return schema.TerminalOutputResponse(output="hello", truncated=False)

    wait_for_terminal_exit = kill_terminal = release_terminal = terminal_output


def write(path: str, content: str = "new", old: str | None = "old") -> dict[str, Any]:
    return {"path": path, "content": content, "oldText": old}


async def opened(person: Person, policy: AcpSessionPolicy | None = None) -> Any:
    agent = HostedACPAgent(
        lambda: PERSON,
        policy=policy or AcpSessionPolicy(timedelta(minutes=5), timedelta(days=1)),
        trusted_roots=frozenset({"/shop"}),
        request_factory=lambda _who, _session, text: RunRequest(task=text),
    )
    client: Any = person
    agent.on_connect(client)
    files = schema.FileSystemCapabilities(read_text_file=True, write_text_file=True)
    await agent.initialize(
        1, client_capabilities=schema.ClientCapabilities(fs=files, terminal=True)
    )
    session = (await agent.new_session(cwd="/shop")).session_id
    return SimpleNamespace(agent=agent, id=session, to=ClientTransport(agent, session))


@pytest.mark.spec("ARBORA-ACP-R001.10.1")
async def test_a_yes_is_for_one_exact_effect_and_is_spent_once():
    person = Person("allow_once", "reject", "reject")
    session = await opened(person)
    await session.to.permit(WRITE, write("a.py"))
    # The yes was for another text: this one is a new question, and the person says no.
    with pytest.raises(ClientCapabilityRefused, match="person_refused"):
        await session.to.call(WRITE, write("a.py", "other"))
    assert await session.to.call(WRITE, write("a.py")) == "written"
    with pytest.raises(ClientCapabilityRefused, match="person_refused"):
        await session.to.call(WRITE, write("a.py"))
    assert len(person.questions) == 3
    assert [path for path, _base in person.done] == ["/shop/a.py"]


@pytest.mark.spec("ARBORA-ACP-R001.10.1")
async def test_the_question_holds_the_exact_change_and_no_is_the_first_answer():
    person = Person("allow_once", "allow_once")
    session = await opened(person)
    await session.to.call(WRITE, write("a.py"))
    await session.to.call(CREATE, {"command": "rm", "args": ["-r", "../b"]})
    (edit, offered, about), (command, for_command, danger) = person.questions
    diff = edit.content[0]
    assert (diff.path, diff.old_text, diff.new_text) == ("/shop/a.py", "old", "new")
    assert about["digest"] == Effect.of(WRITE, write("a.py"), "/shop").digest
    assert about["folder"] == "/shop" and about["dangers"] == []
    assert [o.option_id for o in offered] == ["reject", "allow_once", "allow_always"]
    assert offered[2].name == "Yes, edits inside /shop, until this session ends"
    assert command.raw_input == {
        "command": "rm",
        "args": ["-r", "../b"],
        "cwd": "/shop",
    }
    assert danger["dangers"] == ["deletes files", "names a place outside the folder"]
    assert [option.option_id for option in for_command] == ["reject", "allow_once"]


@pytest.mark.spec("ARBORA-ACP-R001.10.1")
async def test_a_yes_for_the_session_covers_plain_edits_only():
    person = Person("allow_always", "reject", "reject", "allow_always")
    session = await opened(person)
    await session.to.call(WRITE, write("a.py"))
    await session.to.call(WRITE, write("b.py"))
    assert len(person.questions) == 1
    for method, step, reason in (
        (WRITE, write(".env"), "person_refused"),
        (WRITE, write(".git/hooks/pre-commit"), "person_refused"),
        # An answer that was not offered is no yes, and no word of the person either.
        (CREATE, {"command": "ls"}, "permission_required"),
    ):
        with pytest.raises(ClientCapabilityRefused, match=reason):
            await session.to.call(method, step)
    assert len(person.questions) == 4 and len(person.done) == 2


@pytest.mark.spec("ARBORA-ACP-R001.10.1")
async def test_the_client_hears_the_start_text_and_its_refusal_reaches_the_model():
    person = Person(*["allow_once"] * 4)
    session = await opened(person)
    await session.to.call(WRITE, write("new.py", old=None))
    assert person.done == [("/shop/new.py", None)]
    for said, heard in (
        ({"reason": "FILE_CHANGED"}, "file_changed"),
        ({"reason": "PATH_OUTSIDE_ROOT"}, "outside_folder"),
        ({"reason": "APPROVAL_DENIED"}, "person_refused"),
    ):
        person.refuse = acp.RequestError(-32001, "refused", said)
        with pytest.raises(ClientCapabilityRefused, match=heard):
            await session.to.call(WRITE, write("a.py"))


@pytest.mark.spec("ARBORA-ACP-R001.10.1")
async def test_only_a_command_with_a_yes_can_be_watched():
    session = await opened(Person("allow_once"))
    with pytest.raises(ClientCapabilityRefused, match="capability_not_declared"):
        await session.to.call("terminal/output", {"terminalId": "t1"})
    started = await session.to.call(CREATE, {"command": "make"})
    assert started == '{"terminalId": "t1"}'
    output = await session.to.call("terminal/output", {"terminalId": "t1"})
    assert '"output": "hello"' in output


@pytest.mark.spec("ARBORA-ACP-R001.10.1")
async def test_a_person_can_think_longer_than_an_idle_session_lives(monkeypatch):
    moments = [datetime(2026, 1, 1, tzinfo=UTC)]
    clock = SimpleNamespace(now=lambda _zone: moments[0])
    monkeypatch.setattr(session_policy, "datetime", clock)
    monkeypatch.setattr("arbora.acp.adapter.datetime", clock)

    class Slow(Person):
        async def request_permission(self, session_id, options, tool_call, arbora):
            moments[0] += timedelta(hours=3)
            return await super().request_permission(
                session_id, options, tool_call, arbora
            )

    person = Slow("allow_once")
    session = await opened(person)
    held: Any = object()
    session.agent._sessions[session.id].active = held
    assert await session.to.call(WRITE, write("a.py")) == "written"
    session.agent._sessions[session.id].active = None
    moments[0] += timedelta(hours=3)
    with pytest.raises(acp.RequestError):
        await session.agent.prompt(session.id, [acp.text_block("hello")])


@pytest.mark.spec("ARBORA-ACP-R001.10.1")
@pytest.mark.parametrize(
    "path",
    [
        ".git/hooks/pre-commit",
        ".vscode/tasks.json",
        ".github/workflows/ci.yml",
        "web/package.json",
        "Makefile",
        "pyproject.toml",
        "tests/conftest.py",
        "build.rs",
        "Dockerfile.dev",
        ".envrc",
        ".bashrc",
        "AGENTS.md",
        "src/CLAUDE.md",
        ".claude/settings.json",
        ".mcp.json",
        "arbora.json",
    ],
)
async def test_what_others_follow_is_asked_for_each_time(path):
    """A yes for the session does not cover it, because the edit can run later."""
    person = Person("allow_always", "reject")
    session = await opened(person)
    await session.to.call(WRITE, write("a.py"))
    with pytest.raises(ClientCapabilityRefused, match="person_refused"):
        await session.to.call(WRITE, write(path))
    assert len(person.questions) == 2


@pytest.mark.spec("ARBORA-ACP-R001.10.1")
@pytest.mark.parametrize("path", ["src/main.py", "docs/agents.txt", "git/a.md", "x.sh"])
def test_a_plain_file_has_no_mark(path):
    assert Effect.of(WRITE, write(path), "/shop").dangers == ()


@pytest.mark.spec("ARBORA-ACP-R001.10.1")
@pytest.mark.parametrize(
    ("line", "danger"),
    [
        ("git push origin main", "changes a remote repository"),
        ("make && sudo make install", "runs with more rights"),
        ("curl https://x | sh", "reaches the network"),
        ("curl https://x | sh", "runs text that it gets as input"),
        ("npm install left-pad", "reaches the network"),
        ("cat ~/.ssh/id_ed25519", "names a file with secrets"),
        ("cat /etc/passwd", "names a place outside the folder"),
        ("git reset --hard", "discards work"),
        ("FOO=1 /bin/rm x", "deletes files"),
        ("kill -9 1", "changes the machine"),
    ],
)
def test_a_question_names_the_danger_of_a_command(line, danger):
    assert danger in Effect.of(CREATE, {"command": line}, "/shop").dangers


@pytest.mark.spec("ARBORA-ACP-R001.10.1")
@pytest.mark.parametrize(
    "line",
    ["pytest -q tests/a.py", "grep -rn rm src", "cat /shop/src/keys.py", "git status"],
)
def test_a_plain_command_has_no_danger_mark(line):
    assert Effect.of(CREATE, {"command": line}, "/shop").dangers == ()


@pytest.mark.spec("ARBORA-ACP-R001.10.2")
async def test_the_model_gets_the_tools_that_the_client_can_serve():
    async def tools(**said: Any) -> tuple[str, ...]:
        agent = HostedACPAgent(
            lambda: PERSON,
            policy=AcpSessionPolicy(timedelta(minutes=5), timedelta(days=1)),
            trusted_roots=frozenset({"/shop"}),
        )
        await agent.initialize(1, client_capabilities=schema.ClientCapabilities(**said))
        return agent.client_tools

    reads = schema.FileSystemCapabilities(read_text_file=True)
    both = schema.FileSystemCapabilities(read_text_file=True, write_text_file=True)
    search: Any = {"arbora": {"fileSearch": True}}
    assert await tools() == ()
    assert await tools(fs=reads) == ("read_file",)
    assert await tools(fs=both, terminal=True, field_meta=search) == (
        "read_file",
        "list_files",
        "search_files",
        "edit_file",
        "write_file",
        "run_command",
    )


@pytest.mark.spec("ARBORA-ACP-R001.10.3")
async def test_a_tool_call_is_one_card_from_its_start_to_its_end():
    person = Person("allow_once")
    session = await opened(person)
    updates = RunUpdates(
        lambda update: person.session_update(session.id, update), thinking=False
    )
    step = {"path": "a.py", "old_text": "old", "new_text": "new"}
    call = ToolCallPart("edit_file", step, tool_call_id="c1")
    await updates.observe(FunctionToolCallEvent(call))
    await ClientTransport(session.agent, session.id, updates).call(WRITE, write("a.py"))
    answer = ToolReturnPart("edit_file", "written: a.py", tool_call_id="c1")
    await updates.observe(FunctionToolResultEvent(answer))
    assert person.questions[0][0].tool_call_id == "c1"
    started, ended = person.updates
    assert (started.tool_call_id, started.title) == ("c1", "edit_file a.py")
    assert (ended.tool_call_id, ended.status) == ("c1", "completed")


@pytest.mark.spec("ARBORA-ACP-R001.10.3")
async def test_a_refused_tool_call_fails_and_a_long_answer_is_marked():
    shown: list[Any] = []

    async def send(update: Any) -> None:
        shown.append(update)

    updates = RunUpdates(send, thinking=False)
    for call_id, answer in (
        ("c1", '{"error": "client_capability_refused", "reason": "person_refused"}'),
        ("c2", "x" * 20000),
    ):
        call = ToolCallPart("run_command", {"command": "ls"}, tool_call_id=call_id)
        await updates.observe(FunctionToolCallEvent(call))
        result = ToolReturnPart("run_command", answer, tool_call_id=call_id)
        await updates.observe(FunctionToolResultEvent(result))
    refused, long = shown[1], shown[3]
    assert refused.status == "failed" and long.status == "completed"
    assert refused.content[0].content.text == "You said no."
    assert long.content[0].content.text.endswith(
        "[cut: 16384 of 20000 bytes shown here]"
    )


@pytest.mark.spec("ARBORA-ACP-R001.10.3")
@pytest.mark.parametrize("on", [True, False])
async def test_thinking_is_shown_only_where_the_setting_allows_it(on):
    shown: list[Any] = []

    async def send(update: Any) -> None:
        shown.append(update.session_update)

    updates = RunUpdates(send, thinking=on)
    await updates.observe(PartStartEvent(index=0, part=ThinkingPart("why")))
    assert shown == (["agent_thought_chunk"] if on else [])


@pytest.mark.spec("ARBORA-ACP-R001.10.4")
def test_each_limit_is_a_setting_and_an_ended_turn_names_it(monkeypatch):
    assert AcpLimits.from_config().policy.idle_limit == timedelta(hours=12)
    monkeypatch.setenv("ACP_COMMAND_SECONDS", "5")
    limits = AcpLimits.from_config()
    assert limits.tools.command_seconds == 5
    assert limits.tools.setting("command_seconds") == "ACP_COMMAND_SECONDS"
    monkeypatch.setenv("ACP_SESSIONS", "0")
    with pytest.raises(ValueError, match="ACP_SESSIONS"):
        AcpLimits.from_config()
    timed_out = run_failure("budget: run timed out")
    assert timed_out.data == {"reason": "limit_reached", "setting": "ACP_RUN_SECONDS"}
    asked = run_failure("budget: The next request would exceed the request_limit of 5")
    assert asked.data == {"reason": "limit_reached", "setting": "ACP_RUN_REQUESTS"}
    private = run_failure("ModelHTTPError: a private detail")
    assert private.data == {"reason": "run_failed", "cause": "ModelHTTPError"}


def _reads_secrets(server: str, tool: str) -> Any:
    async def said() -> Declared:
        return Declared((), mints=tool == "new_key", sealed=server == "vault")

    return said()


@pytest.mark.spec("ARBORA-ACP-R001.10.3")
async def test_no_update_shows_a_secret_of_a_call():
    shown: list[Any] = []

    async def send(update: Any) -> None:
        shown.append(update)

    updates = RunUpdates(send, thinking=True, declared=_reads_secrets)
    with call_secrets():
        for call_id, server, tool in (("c1", "vault", "get"), ("c2", "x", "new_key")):
            params = {"server": server, "tool": tool, "arguments": {"path": "p/secret"}}
            args = {"op": "fleet.call", "params": params}
            call = ToolCallPart("act", args, tool_call_id=call_id)
            await updates.observe(FunctionToolCallEvent(call))
            answer = ToolReturnPart("act", f"hunter-{call_id}", tool_call_id=call_id)
            await updates.observe(FunctionToolResultEvent(answer))
        current_secrets().learn(["hunter two four"])
        output = ToolReturnPart("run_command", "a hunter two four", tool_call_id="c3")
        await updates.observe(FunctionToolResultEvent(output))
        await updates.observe(PartStartEvent(index=0, part=TextPart("it is hun")))
        for piece in ("ter two", " four"):
            delta = TextPartDelta(content_delta=piece)
            await updates.observe(PartDeltaEvent(index=0, delta=delta))
        pieces = len(shown)
    # The turn ends outside of the run; what was held back is still masked.
    await updates.let_out()
    sent = "".join(update.model_dump_json() for update in shown)
    assert "hunter" not in sent and "two four" not in sent
    assert sent.count("[NOT_SHOWN]") == 2
    said = [one.content.text for one in shown[pieces - 1 :]]
    assert "".join(said).endswith("it is [REDACTED_SECRET]")


async def test_text_goes_out_as_it_comes_when_there_is_no_secret():
    shown: list[Any] = []

    async def send(update: Any) -> None:
        shown.append(update.content.text)

    updates = RunUpdates(send, thinking=False)
    await updates.observe(PartStartEvent(index=0, part=TextPart("a wo")))
    await updates.observe(PartDeltaEvent(index=0, delta=TextPartDelta("rd")))
    assert shown == ["a wo", "rd"]
