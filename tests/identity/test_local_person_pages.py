"""Without the web interface each arbora has a page for decisions (ARBORA-IDENTITY-R004.6).

Two arboras run beside each other as the documentation starts them: one over HTTP and one
that a client starts over stdio. Engine, connector, page and the command ``arbora open``
are real. In each of them a program asks for a deletion and the person decides on its page.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport

from tests.test_real_anonymous_boot import anonymous_boot

pytestmark = [pytest.mark.real_boot, pytest.mark.spec("ARBORA-IDENTITY-R004.6")]

ARBORA = shutil.which("arbora", path=str(Path(sys.executable).parent)) or "arbora"
OPEN = re.compile(r"arbora open --port (\d+) --approval (action_approval:[\w:.-]+)")

Ask = Callable[..., Awaitable[str]]


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    root = tmp_path_factory.mktemp("pages")
    connector = {
        "command": sys.executable,
        "args": [str(Path(__file__).parent.parent / "_voucher_connector.py")],
        "env": {"EFFECTS": str(root / "effects")},
    }
    with anonymous_boot(root, servers={"wiper": connector}) as running:
        yield running


def _wiped(stack: dict[str, Any]) -> list[str]:
    effects = Path(stack["root"]) / "effects"
    return effects.read_text().split() if effects.exists() else []


def _command(stack: dict[str, Any], *words: str) -> subprocess.CompletedProcess[str]:
    """What the person types on this computer."""
    return subprocess.run(
        [ARBORA, *words],
        env=stack["server_env"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _asking(client: Client[Any]) -> Ask:
    async def ask(path: str, plan: str = "") -> str:
        given: dict[str, Any] = {
            "op": "fleet.call",
            "params": {"server": "wiper", "tool": "wipe", "arguments": {"path": path}},
            "idempotency_key": uuid.uuid4().hex,
        }
        given |= {"plan_ref": plan, "execute": True} if plan else {}
        answer = await client.call_tool("act", given, raise_on_error=False)
        first: Any = answer.content[0]
        said = answer.structured_content or first.text
        return json.dumps(said).replace('\\"', '"')

    return ask


def _door(stack: dict[str, Any], way: str) -> Any:
    if way == "http":
        return StreamableHttpTransport(f"{stack['url']}/mcp", headers=stack["proof"])
    return StdioTransport(
        ARBORA,
        ["--transport", "stdio"],
        env=stack["server_env"],
        keep_alive=False,
        log_file=Path(stack["root"]) / "stdio.log",
    )


async def _planned(ask: Ask, path: str) -> str:
    """The plan of the deletion, once the started connector is known."""
    for _ in range(60):
        said = await ask(path)
        found = re.search(r"arbora_plan:[0-9a-f]{48}", said)
        if found is not None:
            return found[0]
        await asyncio.sleep(2)
    raise AssertionError(said)


@contextmanager
def _session(shown: str) -> Iterator[httpx.Client]:
    """The page of the printed address, after the browser has used its code."""
    url = urlsplit(shown.split()[0])
    origin = f"http://{url.netloc}"
    with httpx.Client(
        base_url=origin, headers={"origin": origin}, timeout=120, trust_env=False
    ) as page:
        assert "<html" in page.get(url.path).text
        code = url.fragment.removeprefix("code=")
        session = page.post("/local/session", json={"code": code})
        assert session.status_code == 200, session.text
        page.headers["x-arbora-page-session"] = session.json()["session"]
        yield page


def _decide(page: httpx.Client, waits: str) -> dict[str, Any]:
    """Read the waiting request and approve it, as the page does."""
    shown = page.post("/api/v1/ops/approvals.get", json={"approval_id": waits}).text
    digest = re.search(r'"plan_digest": ?"([0-9a-f]{64})"', shown)
    assert digest is not None, shown
    decision = {
        "approval_id": waits,
        "decision": "approved",
        "plan_digest": digest[1],
        "reason": "It may go.",
    }
    key = {"idempotency-key": uuid.uuid4().hex}
    answer = page.post("/api/v1/ops/approvals.decide", json=decision, headers=key)
    return dict(answer.json())


def _serves_only_decisions(page: httpx.Client) -> None:
    for op in ("fleet.call", "memory.write", "query.uql", "approvals.bypass.set"):
        assert page.post(f"/api/v1/ops/{op}", json={}).status_code == 404, op
    for path in ("/mcp", "/api/apps", "/openapi.json", "/health", "/city"):
        assert page.get(path).status_code == 404, path


@pytest.mark.parametrize("way", ["http", "stdio"])
async def test_a_deletion_is_confirmed_on_the_page_of_the_process_that_asked(
    stack: dict[str, Any], way: str
) -> None:
    before, path = _wiped(stack), f"/{way}"
    async with Client(_door(stack, way), init_timeout=180) as client:
        ask = _asking(client)
        plan = await _planned(ask, path)
        held = await ask(path, plan)
        assert "APPROVAL_REQUIRED" in held and _wiped(stack) == before, held
        named = OPEN.search(held)
        assert named is not None, held
        port, waits = named.groups()

        opened = await asyncio.to_thread(
            _command, stack, *named[0].split()[1:], "--print"
        )
        assert opened.returncode == 0, opened.stderr
        assert f"127.0.0.1:{port}/console/approve/{waits}#code=" in opened.stdout
        with _session(opened.stdout) as page:
            await asyncio.to_thread(_serves_only_decisions, page)
            decided = await asyncio.to_thread(_decide, page, waits)
        assert decided["ok"] is True, decided
        done = await ask(path, plan)
        assert _wiped(stack) == [*before, path], done
        await ask(path, plan)
        assert _wiped(stack) == [*before, path]


async def test_the_page_of_another_process_decides_nothing_and_none_is_guessed(
    stack: dict[str, Any],
) -> None:
    before = _wiped(stack)
    async with Client(_door(stack, "stdio"), init_timeout=180) as client:
        ask = _asking(client)
        plan = await _planned(ask, "/elsewhere")
        named = OPEN.search(await ask("/elsewhere", plan))
        assert named is not None

        guessed = await asyncio.to_thread(_command, stack, "open")
        assert guessed.returncode == 1 and named[1] in guessed.stderr, guessed
        listener = str(urlsplit(stack["url"]).port)
        other = await asyncio.to_thread(
            _command, stack, "open", "--port", listener, "--print"
        )
        assert other.returncode == 0 and f":{named[1]}/" not in other.stdout, other
        with _session(other.stdout) as page:
            decided = await asyncio.to_thread(_decide, page, named[2])
        told = json.dumps(decided)
        assert decided["ok"] is False and "asked_by_another_arbora" in told, told
        # Nothing was spoiled: the call still waits, and its own page decides.
        still = await ask("/elsewhere", plan)
        assert _wiped(stack) == before and OPEN.search(still), still
        opened = await asyncio.to_thread(
            _command, stack, *named[0].split()[1:], "--print"
        )
        with _session(opened.stdout) as page:
            decided = await asyncio.to_thread(_decide, page, named[2])
        assert decided["ok"] is True, decided
        await ask("/elsewhere", plan)
        assert _wiped(stack) == [*before, "/elsewhere"]

    # The stdio process has ended, and nothing of its page is left to be found.
    deadline = time.monotonic() + 30
    while (
        left := await asyncio.to_thread(_command, stack, "open", "--print")
    ).returncode:
        assert time.monotonic() < deadline, left.stderr
        await asyncio.sleep(1)
    assert f":{named[1]}/" not in left.stdout
