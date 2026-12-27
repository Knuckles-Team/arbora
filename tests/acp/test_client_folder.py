"""A folder of a person is never a folder of the server (ARBORA-ACP-R001.11)."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import acp
import pytest
from acp import schema
from meristem.graph import RunRequest
from meristem.host_ports import ClientCapabilityRefused

from arbora.acp.adapter import HostedACPAgent
from arbora.acp.client_folders import ClientFolderAccess, peer_of
from arbora.acp.client_transport import ClientTransport
from arbora.acp.coding_session import no_client_folders as off
from arbora.acp.effects import Effect
from arbora.acp.session_policy import AcpSessionPolicy
from tests.acp.test_client_effects import CREATE, PERSON, WRITE, Person, write

READ, LIST, SEARCH = "fs/read_text_file", "fs/list_files", "fs/search_files"
#: What a server does when it touches a disk or starts something, by the word of Python.
_FILES = ("open", "os.listdir", "os.scandir", "os.remove", "os.rename", "os.mkdir")
_STARTS = ("subprocess.Popen", "os.exec", "os.posix_spawn", "os.system", "os.fork")
_WATCHED: list[tuple[str, str]] | None = None


def _heard(event: str, args: tuple[Any, ...]) -> None:
    if _WATCHED is not None and event in (*_FILES, *_STARTS):
        _WATCHED.append((event, str(args[0]) if args else ""))


sys.addaudithook(_heard)


@pytest.fixture
def watched(monkeypatch):
    """Every file and process call of this process, and each look at a path."""
    global _WATCHED
    calls: list[tuple[str, str]] = []
    for name in ("stat", "lstat", "readlink", "access"):
        real = getattr(os, name)

        def look(path, *args, _real=real, _name=name, **kwargs):
            calls.append((f"os.{_name}", str(path)))
            return _real(path, *args, **kwargs)

        monkeypatch.setattr(os, name, look)
    _WATCHED = calls
    yield calls
    _WATCHED = None


def under(calls: list[tuple[str, str]], label: str) -> list[tuple[str, str]]:
    return [
        call for call in calls if call[0] in _STARTS or call[1].startswith(str(label))
    ]


class Files(Person):
    """A client with a folder of its own that has the name of a folder of the server."""

    async def read_text_file(self, session_id, path, **wanted):
        self.done.append(("read", path))
        return SimpleNamespace(content="of the person")

    async def ext_method(self, method, params):
        self.done.append((method, params.get("path") or params.get("pattern")))
        return {"content": "of the person"}


async def opened(
    person: Any, label: str, *, folder: str | None = "client", **said: Any
) -> Any:
    options = {
        "client_folders": lambda: None,
        "trusted_roots": frozenset(),
        **said.pop("host", {}),
    }
    agent = HostedACPAgent(
        lambda: PERSON,
        policy=AcpSessionPolicy(timedelta(minutes=5), timedelta(days=1)),
        request_factory=lambda _who, _session, text: RunRequest(task=text),
        **options,
    )
    agent.on_connect(person)
    files = schema.FileSystemCapabilities(read_text_file=True, write_text_file=True)
    search: Any = {"arbora": {"fileSearch": True}}
    able = said.pop(
        "able",
        schema.ClientCapabilities(fs=files, terminal=True, field_meta=search),
    )
    await agent.initialize(1, client_capabilities=able)
    kind: dict[str, Any] = {"arbora": {"folder": folder}} if folder else {}
    session = (await agent.new_session(cwd=label, **kind)).session_id
    return SimpleNamespace(agent=agent, id=session, to=ClientTransport(agent, session))


STEPS: tuple[tuple[str, dict[str, Any]], ...] = (
    (READ, {"path": "hostname"}),
    (LIST, {"path": "."}),
    (SEARCH, {"pattern": "root"}),
    (WRITE, write("hostname")),
    (CREATE, {"command": "cat", "args": ["hostname"]}),
)


@pytest.mark.spec("ARBORA-ACP-R001.11.1")
@pytest.mark.parametrize("label", ["/etc", str(Path.home())])
async def test_a_label_that_exists_on_the_server_causes_no_file_or_process_call(
    label, watched
):
    person = Files("allow_once", "allow_once")
    session = await opened(person, label)
    for method, params in STEPS:
        await session.to.call(method, params)
    assert under(watched, label) == []
    assert len(person.done) == len(STEPS)
    # The watch itself works: the same calls by the server are heard.
    os.stat(label)
    os.listdir(label)
    subprocess.run(["true"], check=True)
    assert {name for name, _path in under(watched, label)} >= {
        "os.stat",
        "os.listdir",
        "subprocess.Popen",
    }


@pytest.mark.spec("ARBORA-ACP-R001.11.1")
@pytest.mark.parametrize("why", ["gone", "refuses", "can not"])
async def test_nothing_falls_back_to_the_server(why, watched):
    class Refusing(Files):
        async def _no(self, *args: Any, **kwargs: Any) -> Any:
            raise acp.RequestError(-32001, "no", {"reason": "PATH_OUTSIDE_ROOT"})

        read_text_file = write_text_file = create_terminal = ext_method = _no

    person = Refusing("allow_once", "allow_once") if why == "refuses" else Files()
    able = {"able": schema.ClientCapabilities()} if why == "can not" else {}
    session = await opened(person, "/etc", **able)
    if why == "gone":
        session.agent._client = None
    said = set()
    for method, params in STEPS:
        with pytest.raises(ClientCapabilityRefused) as refused:
            await session.to.call(method, params)
        said.add(refused.value.reason)
    expected = {
        "gone": "client_disconnected",
        "refuses": "permission_denied",
        "can not": "capability_not_declared",
    }
    assert said == {expected[why]}
    assert under(watched, "/etc") == [] and person.done == []


@pytest.mark.spec("ARBORA-ACP-R001.11.1")
async def test_a_folder_of_the_server_still_needs_the_list():
    for folder in (None, "server"):
        with pytest.raises(acp.RequestError) as refused:
            await opened(Files(), "/etc", folder=folder)
        assert refused.value.data == {"reason": "untrusted_root"}
        listed = {"trusted_roots": frozenset({"/etc"})}
        await opened(Files(), "/etc", folder=folder, host=listed)
    # The list opens nothing for a client folder, and an unknown kind is refused.
    closed = {
        "trusted_roots": frozenset({"/etc"}),
        "client_folders": off,
    }
    with pytest.raises(acp.RequestError) as refused:
        await opened(Files(), "/etc", host=closed)
    assert refused.value.data["reason"] == "client_folders_off"
    with pytest.raises(acp.RequestError):
        await opened(Files(), "/etc", folder="mine")


def caller(*groups: str, signed_in: bool = True) -> Any:
    actor = SimpleNamespace(authenticated=signed_in, groups=groups)
    return lambda: SimpleNamespace(actor=actor)


async def refusal(access: ClientFolderAccess) -> Any:
    try:
        await opened(Files(), "/work", host={"client_folders": access.require})
    except acp.RequestError as refused:
        return refused.data
    return None


@pytest.mark.spec("ARBORA-ACP-R001.11.2")
async def test_the_switch_and_the_groups_name_their_setting(monkeypatch):
    ann = ClientFolderAccess(caller("staff"), "192.0.2.7")
    assert await refusal(ann) is None
    monkeypatch.setenv("ACP_CLIENT_FOLDER_GROUPS", '["coders"]')
    assert await refusal(ann) == {
        "reason": "not_in_group",
        "setting": "ACP_CLIENT_FOLDER_GROUPS",
    }
    coder = ClientFolderAccess(caller("staff", "coders"), "192.0.2.7")
    assert await refusal(coder) is None
    monkeypatch.setenv("ACP_CLIENT_FOLDERS", "false")
    assert await refusal(coder) == {
        "reason": "client_folders_off",
        "setting": "ACP_CLIENT_FOLDERS",
    }


@pytest.mark.spec("ARBORA-ACP-R001.11.2")
async def test_without_sign_in_only_the_loopback_address_opens_one():
    def asked(host: str | None, **headers: str) -> str:
        client = SimpleNamespace(host=host) if host else None
        return peer_of(SimpleNamespace(client=client, headers=headers))

    nobody = caller(signed_in=False)
    for peer in (asked("127.0.0.1"), asked("::1")):
        assert await refusal(ClientFolderAccess(nobody, peer)) is None
    through_another = asked("127.0.0.1", **{"x-forwarded-for": "192.0.2.7"})
    for peer in (asked("192.0.2.7"), asked(None), through_another, "localhost.evil"):
        refused = await refusal(ClientFolderAccess(nobody, peer))
        assert refused == {"reason": "loopback_only"}


@pytest.mark.spec("ARBORA-ACP-R001.11.2")
async def test_a_right_that_was_withdrawn_ends_the_next_effect(monkeypatch):
    person = Files("allow_always")
    access = ClientFolderAccess(caller("staff"), "192.0.2.7")
    session = await opened(person, "/work", host={"client_folders": access.require})
    await session.to.call(WRITE, write("a.py"))
    monkeypatch.setenv("ACP_CLIENT_FOLDERS", "false")
    for method, params in STEPS:
        with pytest.raises(ClientCapabilityRefused, match="not_allowed") as refused:
            await session.to.call(method, params)
        assert refused.value.limit == "ACP_CLIENT_FOLDERS"
    assert len(person.done) == 1


@pytest.mark.spec("ARBORA-ACP-R001.11.7")
async def test_a_standing_yes_is_listed_and_withdrawn():
    person = Files("allow_always", "reject", "reject")
    session = await opened(person, "/work")
    other = await session.agent.new_session(cwd="/work", arbora={"folder": "client"})
    asked = {"sessionId": session.id}
    assert (await session.agent.ext_method("session/standing", asked))["allowed"] == []
    await session.to.call(WRITE, write("a.py"))
    await session.to.call(WRITE, write("b.py"))
    assert len(person.questions) == 1
    listed = await session.agent.ext_method("session/standing", asked)
    assert listed == {"folder": "/work", "allowed": [WRITE]}
    # Another session of the same person in the same folder has no part of it.
    with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
        await ClientTransport(session.agent, other.session_id).call(
            WRITE, write("c.py")
        )
    left = await session.agent.ext_method("session/withdraw", asked)
    assert left["allowed"] == []
    with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
        await session.to.call(WRITE, write("d.py"))
    assert [path for path, _base in person.done] == ["/work/a.py", "/work/b.py"]


@pytest.mark.spec("ARBORA-ACP-R001.11.8")
async def test_the_path_of_a_person_is_in_no_log(caplog):
    caplog.set_level("DEBUG")
    label = "/work/ann-example/shop"
    session = await opened(Files("allow_once", "reject"), label)
    await session.to.call(WRITE, write("a.py"))
    with pytest.raises(ClientCapabilityRefused):
        await session.to.call(CREATE, {"command": "ls"})
    with pytest.raises(acp.RequestError):
        await opened(Files(), label, folder="client", host={"client_folders": off})
    told = [record.__dict__ for record in caplog.records]
    assert [one["acp"]["workspace_root"] for one in told if "acp" in one] == [
        "client folder"
    ] * 4
    assert "ann-example" not in str(told)


@pytest.mark.spec("ARBORA-ACP-R001.11.9")
@pytest.mark.parametrize(
    ("sent", "reason"),
    [
        (None, "invalid_response"),
        (["a"], "invalid_response"),
        ("\ud800", "invalid_response"),
        ("ü" * 60, "request_limit"),
    ],
)
async def test_an_answer_of_the_client_is_checked_and_stays_content(sent, reason):
    class Odd(Files):
        async def read_text_file(self, session_id, path, **wanted):
            return SimpleNamespace(content=sent)

        async def ext_method(self, method, params):
            return {"content": sent}

        async def create_terminal(self, session_id, command, **more):
            return SimpleNamespace(terminal_id=sent)

    person = Odd("allow_once")
    session = await opened(person, "/work", host={"max_answer_bytes": 100})
    for method, params in STEPS[:3]:
        with pytest.raises(ClientCapabilityRefused, match=reason):
            await session.to.call(method, params)
    if reason != "request_limit":
        with pytest.raises(ClientCapabilityRefused, match=reason):
            await session.to.call(*STEPS[4])
    # An answer that reads like a yes is still only the text of a file.
    sent = "allow_always"
    assert await session.to.call(*STEPS[0]) == "allow_always"
    assert (
        await session.agent.ext_method("session/standing", {"sessionId": session.id})
    )["allowed"] == []


@pytest.mark.spec("ARBORA-ACP-R001.10.1")
def test_the_shown_command_keeps_each_argument_apart():
    shown = Effect.of(CREATE, {"command": "echo", "args": ["a b", "c"]}, "/work")
    assert shown.line == "echo 'a b' c"
    assert Effect.of(CREATE, {"command": "ls -l | wc"}, "/work").line == "ls -l | wc"


@pytest.mark.spec("ARBORA-ACP-R001.10.1")
@pytest.mark.parametrize("name", [".env", "certs/site.pem", ".ssh/id_ed25519"])
async def test_a_file_with_secrets_is_read_only_after_a_yes(name):
    person = Files("reject", "allow_once", "reject")
    session = await opened(person, "/work")
    assert await session.to.call(READ, {"path": "a.py"}) == "of the person"
    with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
        await session.to.call(READ, {"path": name})
    assert await session.to.call(READ, {"path": name}) == "of the person"
    # The yes was for one read, and the next one asks again.
    with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
        await session.to.call(READ, {"path": name})
    assert person.done == [("read", "/work/a.py"), ("read", f"/work/{name}")]


@pytest.mark.spec("ARBORA-ACP-R001.10.1")
async def test_a_search_never_brings_the_text_of_a_file_with_secrets():
    class Searched(Files):
        async def ext_method(self, method, params):
            lines = ["a.py:3: key = read()", ".env:1: KEY=hidden", "b/x.pem:9: hidden"]
            return {"content": "\n".join([*lines, "c.py:1: import key"])}

    session = await opened(Searched(), "/work")
    found = await session.to.call(SEARCH, {"pattern": "key"})
    assert found == "a.py:3: key = read()\nc.py:1: import key"
