"""A person at their own machine: a real folder, real commands and their answers."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import acp
import httpx
from acp import schema

from tests.acp.test_http_transport import http_writer, text_or_not_found

FOLDER = {"arbora": {"folder": "client"}}


class FolderPerson:
    """What a terminal does for arbora; ``answers`` are given one after the other."""

    def __init__(self, root: Path, *answers: str) -> None:
        self.root, self.answers = root, list(answers)
        self.updates: list[Any] = []
        self.notices: list[tuple[str, dict[str, Any]]] = []
        self.questions: list[Any] = []
        self.ran: dict[str, asyncio.Task[tuple[str, int]]] = {}
        self.wrote: list[str] = []
        #: Set to hold the answer of a question until a test lets it go.
        self.may_answer = asyncio.Event()
        self.may_answer.set()
        self.asked = asyncio.Event()

    def _at(self, path: str) -> Path:
        target = (self.root / path).resolve()
        assert target.is_relative_to(self.root)
        return target

    async def session_update(self, session_id: str, update: Any, **_: Any) -> None:
        self.updates.append(update)

    async def read_text_file(self, path: str, **_: Any) -> Any:
        return schema.ReadTextFileResponse(content=text_or_not_found(self._at(path)))

    async def write_text_file(self, path: str, content: str, **_: Any) -> Any:
        self._at(path).write_text(content)
        self.wrote.append(path)
        return schema.WriteTextFileResponse()

    async def request_permission(self, options: Any, tool_call: Any, **_: Any) -> Any:
        self.questions.append((tool_call, [one.option_id for one in options]))
        self.asked.set()
        await self.may_answer.wait()
        chosen = self.answers.pop(0)
        said = schema.AllowedOutcome(outcome="selected", option_id=chosen)
        return schema.RequestPermissionResponse(outcome=said)

    async def create_terminal(self, command: str, args: Any = None, **_: Any) -> Any:
        ran = await asyncio.create_subprocess_exec(
            command,
            *(args or ()),
            cwd=self.root,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )

        async def finished() -> tuple[str, int]:
            output, _errors = await ran.communicate()
            return output.decode(), int(ran.returncode or 0)

        # The command goes on when the connection breaks, as in a terminal.
        name = uuid4().hex
        self.ran[name] = asyncio.create_task(finished())
        return schema.CreateTerminalResponse(terminal_id=name)

    async def terminal_output(self, terminal_id: str, **_: Any) -> Any:
        output, code = await self.ran[terminal_id]
        ended = schema.TerminalExitStatus(exit_code=code)
        return schema.TerminalOutputResponse(
            output=output, truncated=False, exit_status=ended
        )

    async def wait_for_terminal_exit(self, terminal_id: str, **_: Any) -> Any:
        _output, code = await asyncio.shield(self.ran[terminal_id])
        return schema.WaitForTerminalExitResponse(exit_code=code)

    async def release_terminal(self, terminal_id: str, **_: Any) -> Any:
        return schema.ReleaseTerminalResponse()

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        files = sorted(p for p in self.root.rglob("*") if p.is_file())
        names = [str(p.relative_to(self.root)) for p in files]
        if method == "fs/search_files":
            word = params["pattern"]
            names = [n for n in names if word in (self.root / n).read_text()]
        return {"content": "\n".join(names)}

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        self.notices.append((method, params))

    def said(self, kind: str = "agent_message_chunk") -> str:
        shown = [one for one in self.updates if one.session_update == kind]
        return "".join(one.content.text for one in shown)

    @property
    def cards(self) -> list[Any]:
        kinds = ("tool_call", "tool_call_update")
        return [one for one in self.updates if one.session_update in kinds]


def digest_of(folder: Path) -> str:
    """The content of a whole folder, to show that nothing in it changed."""
    kept = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        kept.update(str(path).encode() + path.read_bytes())
    return kept.hexdigest()


@asynccontextmanager
async def window(
    url: str, proof: Callable[[], dict[str, str]], person: FolderPerson
) -> AsyncIterator[Any]:
    """One connection of a terminal to a running arbora; yields the ACP connection.

    Each request shows the ``proof`` of its moment, so a terminal renews its sign-in.
    """

    async def signed(request: httpx.Request) -> None:
        request.headers.update(proof())

    hooks = {"request": [signed]}
    async with httpx.AsyncClient(
        base_url=url, event_hooks=hooks, timeout=60, trust_env=False
    ) as http:
        created = await http.post("/api/acp/connections")
        assert created.status_code == 201, (created.status_code, created.text)
        path = "/api/acp/connections/" + created.json()["connectionId"]
        async with http.stream("GET", path, timeout=None) as events:
            assert events.status_code == 200
            reader = asyncio.StreamReader(limit=2**24)
            feeding = asyncio.create_task(_receive(events, reader))
            conn = acp.connect_to_agent(
                cast(Any, person), http_writer(http, path), reader
            )
            try:
                await conn.initialize(
                    protocol_version=1,
                    client_capabilities=schema.ClientCapabilities(
                        fs=schema.FileSystemCapabilities(
                            read_text_file=True, write_text_file=True
                        ),
                        terminal=True,
                        field_meta={"arbora": {"fileSearch": True}},
                    ),
                )
                yield conn
            finally:
                feeding.cancel()
                await conn.close()


async def _receive(events: Any, reader: asyncio.StreamReader) -> None:
    try:
        async for line in events.aiter_lines():
            if line.startswith("data: "):
                reader.feed_data(line[6:].encode() + b"\n")
    except httpx.HTTPError:
        pass  # The other side went away; the reader ends like a closed line.
    finally:
        reader.feed_eof()


async def open_folder(conn: Any, folder: Path, **more: Any) -> str:
    said = {**FOLDER["arbora"], **more}
    made = await conn.new_session(cwd=str(folder), arbora=said)
    return str(made.session_id)


async def ask(conn: Any, session: str, text: str) -> Any:
    return await conn.prompt(session_id=session, prompt=[acp.text_block(text)])
