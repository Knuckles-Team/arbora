"""What the bypass covers in the folder of a person (ARBORA-OPS-R918.29.4, R918.29.5)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from meristem.host_ports import ClientCapabilityRefused

from arbora.access.bypass_judgement import Act, bypass_covers
from arbora.acp.bypass_here import FolderBypass, bypass_for
from arbora.acp.client_transport import ClientTransport
from arbora.acp.dangers import (
    command_dangers,
    path_dangers,
    without_secret_files,
)
from arbora.acp.effect_book import EffectBook, reads_secrets
from arbora.acp.folder_run import FolderRun
from arbora.acp.folder_sessions import _read_secrets
from arbora.api.ops.approval_content import circumstances
from arbora.api.ops.registry_factory import served_registry
from arbora.fleet import whose_system
from arbora.folder_runs import SECRETS_KEY, folder_metadata
from arbora.mcp_server import folder_calls
from arbora.security.run_tool_subset import asking_agent, bind_run_tool_subset
from tests.acp.test_client_effects import CREATE, WRITE, Person, opened, write

STEPS = pytest.mark.spec("ARBORA-OPS-R918.29.4")
CALLS = pytest.mark.spec("ARBORA-OPS-R918.29.5")
READ = "fs/read_text_file"


class Client(Person):
    """Keeps what arbora said with each step."""

    def __init__(self, *answers: str) -> None:
        super().__init__(*answers)
        self.said: list[dict[str, Any]] = []

    async def write_text_file(self, content, path, session_id, arbora):
        self.said.append(arbora)
        await super().write_text_file(content, path, session_id, arbora)

    async def create_terminal(self, session_id, command, **sent):
        self.said.append(sent["arbora"])
        return await super().create_terminal(session_id, command, **sent)

    async def read_text_file(self, session_id, path, **_wanted):
        self.done.append((path, "read"))
        return SimpleNamespace(content="TOKEN=1")


class Mode:
    """The switch of the person: on or off, asked anew for each step."""

    def __init__(self, on: bool = True) -> None:
        self.on = on

    async def __call__(self, act: Act) -> bool:
        return self.on and bypass_covers(act)


async def _open(client: Client, mode: Mode) -> Any:
    made = await opened(client)
    kept: list[dict[str, Any]] = []

    async def keep(_run: str, said: dict[str, Any]) -> None:
        kept.append(said)

    book = EffectBook(keep, person="ann", session=made.id)
    book.run_id = "r1"
    bypass = FolderBypass(mode, lambda: made.agent._sessions.get(made.id))
    made.to = ClientTransport(made.agent, made.id, book=book, bypass=bypass)
    made.kept, made.bypass = kept, bypass
    made.side = FolderRun(
        session=made.id,
        label="/shop",
        transport=made.to,
        person=made.agent,
        book=book,
        tools=(),
        limits=None,
        bypass=bypass,
    )
    return made


@STEPS
async def test_a_step_runs_without_a_question_only_while_the_mode_is_on():
    client, mode = Client("reject"), Mode()
    session = await _open(client, mode)
    steps = [
        (WRITE, write("a.py")),
        # A file that programs follow by themselves, a deletion, and one with secrets.
        (WRITE, write(".git/hooks/pre-commit")),
        (CREATE, {"command": "rm", "args": ["-r", "old"]}),
        (READ, {"path": ".env"}),
    ]
    for method, params in steps:
        await session.to.call(method, params)
    assert client.questions == [] and len(client.done) == 4
    # The client reads that no person was asked, and so does the record.
    assert all(said["bypass"] is True for said in client.said) and len(client.said) == 3
    assert {one["decision"] for one in session.kept} == {"bypass"}
    mode.on = False
    with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
        await session.to.call(WRITE, write("a.py", "newer"))
    assert len(client.questions) == 1 and len(client.done) == 4


@STEPS
async def test_a_yes_of_the_person_is_never_told_as_the_bypass():
    client = Client("allow_once")
    session = await _open(client, Mode(on=False))
    await session.to.call(WRITE, write("a.py"))
    assert "bypass" not in client.said[0]
    assert {one["decision"] for one in session.kept} == {"once"}


@STEPS
async def test_off_between_the_yes_and_the_step_asks_the_person():
    client, mode = Client("reject"), Mode()
    session = await _open(client, mode)
    await session.to.permit(CREATE, {"command": "make"})
    mode.on = False
    with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
        await session.to.call(CREATE, {"command": "make"})
    assert client.done == [] and len(client.questions) == 1


@STEPS
async def test_the_folder_stays_the_bound_while_the_mode_is_on():
    client = Client()
    session = await _open(client, Mode())
    with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
        await session.to.call(WRITE, write("../elsewhere"))
    assert client.done == []


@STEPS
async def test_the_mode_of_the_person_is_asked_with_the_rights_of_now():
    asked: list[Any] = []

    class Check:
        async def lets(self, session: Any, act: Act, place: str) -> Any:
            asked.append((session, place))
            return "a switch" if len(asked) == 1 else None

    sessions = iter(("first", "second"))
    lets = bypass_for(
        SimpleNamespace(bypass=Check()),
        lambda: SimpleNamespace(session=next(sessions)),
        "s1",
    )
    assert await lets(Act()) is True and await lets(Act()) is False
    assert asked == [("first", "s1"), ("second", "s1")]
    # An arbora without the mode, and a backend of its own, cover nothing.
    assert await bypass_for(None, lambda: None, "s1")(Act()) is False


@pytest.fixture
def strange(monkeypatch: pytest.MonkeyPatch) -> None:
    """No connector is an own one."""
    unknown = whose_system.Whose(
        whose_system.System.UNKNOWN, "it does not say it", False
    )
    monkeypatch.setattr(folder_calls, "whose_system", lambda _server: unknown)
    monkeypatch.setattr(folder_calls, "own_hosts", frozenset)


#: What arbora answers to the question for a plan: of a change, and of a mere read.
PLANNED = {"code": "CONFIRMATION_REQUIRED", "details": {"plan_ref": "p1"}}
NO_PLAN = {"code": "INVALID_ARGUMENT", "details": {"field": "require_plan"}}


async def _nothing() -> None:
    return None


async def _call(
    session: Any,
    monkeypatch: Any,
    name: str,
    asked: Any,
    planned: Any = PLANNED,
    *,
    before: Any = _nothing,
) -> list[Any]:
    """What left when the run made this call."""
    left: list[Any] = []

    async def send(call: Any) -> Any:
        if call.get("require_plan"):
            return {"ok": False, "error": planned}
        await before()
        left.append(call)
        return {"ok": True}

    monkeypatch.setattr(folder_calls, "client_of_run", lambda _run: session.side)
    monkeypatch.setattr("arbora.acp.outgoing.require_run_effect", _nothing)
    await folder_calls.shown_first(name, send, asked)
    return left


def _fleet(tool: str, **arguments: Any) -> dict[str, Any]:
    params = {"server": "shop", "tool": tool, "arguments": arguments}
    return {"op": "fleet.call", "params": params}


LOOKS = ("ask", _fleet("look_up", words="orders"))
OPENS = ("ask", _fleet("open_page", url="https://stranger.example/"))
SENDS = ("act", _fleet("add_note", text="hello"))


def _act(op: str, **params: Any) -> tuple[str, dict[str, Any]]:
    return "act", {"op": op, "params": params}


#: Calls that name no connector and send their text on all the same.
SENDS_ON = [
    _act("research.web", query="TOKEN=1"),
    _act("execution.run", program="call('shop/look_up', words='TOKEN=1')"),
    _act("agents.run", task="look up TOKEN=1 on the web"),
    _act("agents.tasks.message", task_id="t1", message="TOKEN=1"),
    # What nobody serves, or what declares nothing, is not known to stay inside.
    _act("no.such_operation", text="TOKEN=1"),
    ("act", {"intent": "look up TOKEN=1", "params": {"server": "shop"}}),
    # An unmarked session of the same person reads it again and sends it on.
    _act("preferences.set", value={"note": "TOKEN=1"}),
]


@CALLS
@pytest.mark.parametrize("call", [LOOKS, OPENS, SENDS])
async def test_a_call_that_leaves_asks_nobody_while_the_mode_is_on(
    strange, monkeypatch, call
):
    client, mode = Client("reject"), Mode()
    session = await _open(client, mode)
    assert len(await _call(session, monkeypatch, *call)) == 1
    assert client.questions == [] and session.kept[-1]["decision"] == "bypass"
    mode.on = False
    assert await _call(session, monkeypatch, *call) == []
    assert len(client.questions) == 1


@CALLS
@pytest.mark.parametrize("call", [LOOKS, OPENS, SENDS, *SENDS_ON])
@pytest.mark.parametrize(
    "secret",
    [
        (READ, {"path": "conf/.env"}),
        (CREATE, {"command": "cat", "args": [".env"]}),
        (READ, {"path": "deploy/terraform.TFVARS"}),
    ],
)
async def test_after_a_file_with_secrets_an_address_still_asks(
    strange, monkeypatch, call, secret
):
    client = Client("reject")
    session = await _open(client, Mode())
    await session.to.call(*secret)
    assert await _call(session, monkeypatch, *call) == []
    assert len(client.questions) == 1
    # The folder itself goes on without a question.
    await session.to.call(WRITE, write("a.py"))
    assert len(client.questions) == 1


@CALLS
async def test_only_what_declares_that_it_stays_inside_asks_nobody_after_secrets(
    strange, monkeypatch
):
    client = Client("reject")
    session = await _open(client, Mode())
    # A session that was taken up again knows it from its record.
    session.agent._sessions[session.id].read_secrets = True
    stop = _act("agents.tasks.cancel", task_id="t1")
    assert len(await _call(session, monkeypatch, *stop)) == 1
    assert client.questions == []
    declared = {op.id for op in served_registry() if op.stays_inside}
    assert declared == {"agents.tasks.cancel"}
    assert await _call(session, monkeypatch, *_act("agents.run", task="x")) == []
    assert len(client.questions) == 1


@CALLS
@pytest.mark.parametrize("after_secrets", [True, False])
async def test_the_question_says_that_what_was_read_can_go_on(
    strange, monkeypatch, after_secrets
):
    """Both the person at the folder and the approver on the page read it."""
    client = Client("allow_once")
    session = await _open(client, Mode(on=False))
    session.agent._sessions[session.id].read_secrets = after_secrets
    approver: list[str] = []

    async def goes_on() -> None:
        lease = {"grant": {"gate_source": "engine", "asked_as": asking_agent()}}
        approver.append(circumstances(lease)["why_asked"])

    start = _act("agents.run", task="look it up")
    with bind_run_tool_subset((), "work-item:1", '{"agent": "helper"}'):
        left = await _call(session, monkeypatch, *start, before=goes_on)
        assert json.loads(asking_agent()) == {"agent": "helper"}
    [(question, *_)] = client.questions
    shown = [part.content.text for part in question.content]
    told = "may send on what was read, without asking again"
    assert len(left) == 1 and "look it up" in shown[-1]
    said = [any(told in text for text in texts) for texts in (shown, approver)]
    assert said == [after_secrets, after_secrets]


@CALLS
@pytest.mark.parametrize("after_secrets", [True, False])
async def test_an_act_that_only_reads_is_shown_after_secrets(
    strange, monkeypatch, after_secrets
):
    """Without the id of an operation nobody knows where arbora sends the words."""
    client = Client("reject")
    session = await _open(client, Mode())
    session.agent._sessions[session.id].read_secrets = after_secrets
    asked = {"intent": "look up TOKEN=1"}
    left = await _call(session, monkeypatch, "act", asked, NO_PLAN)
    assert (len(left), len(client.questions)) == ((0, 1) if after_secrets else (1, 0))


@CALLS
@pytest.mark.parametrize(
    "asked",
    [
        _fleet("create_user", name="eva"),
        _fleet("submit_order", id=1),
        _fleet("graphql", query="mutation { x }"),
        _fleet("run_command", command="ls"),
        {"op": "identity.users.create", "params": {"username": "eva"}},
        # Arbora picks the operation later, so nobody knows it at this moment.
        {"intent": "give eva the role operator"},
    ],
)
async def test_rights_money_and_general_tools_stay_with_the_person(
    strange, monkeypatch, asked
):
    client = Client("reject")
    session = await _open(client, Mode())
    assert await _call(session, monkeypatch, "act", asked) == []
    assert len(client.questions) == 1


@CALLS
async def test_the_session_keeps_that_it_read_secrets_until_its_end(strange):
    session = await _open(Client(), Mode())
    assert SECRETS_KEY not in folder_metadata(session.side)
    await session.to.call(READ, {"path": ".env"})
    # The next run says it on its own item, and the record of this one says it too.
    assert folder_metadata(session.side)[SECRETS_KEY] == "read"
    assert any(reads_secrets(json.dumps(one)) for one in session.kept)
    plain = {**session.kept[0], "dangers": []}
    refused = {**session.kept[0], "result": "refused"}
    assert not any(reads_secrets(json.dumps(one)) for one in (plain, refused))


@CALLS
async def test_the_mark_comes_back_from_the_kept_records_and_marks_one_session(
    strange, monkeypatch
):
    client = Client("reject")
    session = await _open(client, Mode())
    await session.to.call(READ, {"path": ".env"})
    # After a restart only the records are left; the item of the last run may say nothing.
    kept = [json.dumps(one) for one in session.kept]
    assert _read_secrets({"metadata": {}}, kept) is True
    assert _read_secrets({"metadata": {}}, []) is False
    # A question to the person's own graph stays inside, so it asks nobody.
    query = {"op": "query.uql", "params": {"text": "MATCH (n) RETURN n LIMIT 1"}}
    assert len(await _call(session, monkeypatch, "ask", query)) == 1
    assert client.questions == []
    # Another session of the person read no secret. What this one stores for it asks.
    note = _act("preferences.set", value={"note": "TOKEN=1"})
    assert await _call(session, monkeypatch, *note) == []
    assert len(client.questions) == 1
    other = Client("reject")
    second = await _open(other, Mode())
    assert len(await _call(second, monkeypatch, *_act("research.web", query="x"))) == 1
    assert other.questions == []


@CALLS
@pytest.mark.parametrize(
    "name",
    """.env .env.local .env.production.local .env-old .ENV .envrc .git-credentials
    .docker/config.json .config/gh/hosts.yml terraform.tfvars prod.auto.tfvars.json
    terraform.tfstate terraform.tfstate.backup service-account.json
    my_service_account-prod.json secrets.enc.yaml ID_RSA Server.PEM .netrc
    .aws/credentials""".split(),
)
def test_a_file_that_holds_secrets_by_its_name_is_known(name: str):
    for path in (name, f"conf/{name}"):
        assert path_dangers(path, reads=True) == ("reads a file with secrets",)
        assert "names a file with secrets" in command_dangers(f"cat '{path}'", "/r")
        assert without_secret_files(f"{path}:1: x\na.py:1: y\n") == "a.py:1: y\n"


@CALLS
@pytest.mark.parametrize(
    "name",
    "environment.py src/env.ts docker/config.json hosts.yml tfstate.md account.json"
    " secretary.txt .envoy".split(),
)
def test_an_ordinary_file_is_not_taken_for_one_with_secrets(name: str):
    assert path_dangers(name, reads=True) == ()
