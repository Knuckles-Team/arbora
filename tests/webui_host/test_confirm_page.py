"""The page for decisions beside an arbora without web interface (ARBORA-IDENTITY-R004.6)."""

from __future__ import annotations

import re
import socket
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from arbora.mcp_server import composition
from arbora.security import anonymous
from arbora.webui_host import confirm_page
from arbora.webui_host.confirm_page import DecisionsOnly

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R004.6")


def _interface() -> Any:
    async def answer(_request: Any) -> PlainTextResponse:
        return PlainTextResponse("the interface")

    methods = ["GET", "POST", "PUT", "DELETE"]
    return Starlette(routes=[Route("/{path:path}", answer, methods=methods)])


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        ("GET", "/", 307),
        ("GET", "/approvals", 200),
        ("GET", "/console/approve/action_approval:x", 200),
        ("GET", "/assets/index-D6toa5-N.js", 200),
        ("GET", "/site.webmanifest", 200),
        ("GET", "/auth/session", 200),
        ("POST", "/local/session", 200),
        ("POST", "/api/v1/ops/approvals.decide", 200),
        ("POST", "/api/v1/ops/approvals.bypass.get", 200),
        ("POST", "/api/v1/ops/approvals.bypass.on", 200),
        ("POST", "/api/v1/ops/approvals.bypass.off", 200),
        ("GET", "/console/bypass", 200),
        ("GET", "/console/confirm/arbora_plan:x", 200),
        ("GET", "/api/v1/console/confirmations/arbora_plan:x", 200),
        ("POST", "/api/v1/console/confirmations/arbora_plan:x/confirm", 200),
        ("POST", "/api/v1/console/confirmations/arbora_plan:x/sign-in", 404),
        ("GET", "/api/v1/console/approvals/action_approval:x", 200),
        ("POST", "/api/v1/console/approvals/action_approval:x/confirm", 200),
        ("DELETE", "/api/v1/ops/approvals.decide", 404),
        ("POST", "/api/v1/ops/approvals.bypass.on/more", 404),
        ("POST", "/api/v1/ops/approvals.decide/more", 404),
        ("GET", "/api/v1/ops/fleet.call", 404),
        ("POST", "/api/v1/ops/fleet.call", 404),
        ("GET", "/api/settings.js", 404),
        ("POST", "/approvals", 404),
        ("GET", "/openapi.json", 404),
        ("POST", "/mcp", 404),
        ("GET", "/chat", 404),
    ],
)
async def test_only_what_the_page_for_decisions_needs_is_served(
    method: str, path: str, status: int
) -> None:
    transport = httpx.ASGITransport(app=DecisionsOnly(_interface))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1"
    ) as client:
        assert (await client.request(method, path)).status_code == status


def test_a_live_connection_is_refused() -> None:
    from starlette.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    client = TestClient(DecisionsOnly(_interface))
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws/dashboard"):
        pass


async def test_the_packaged_interface_has_the_page_that_a_refusal_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Of the installed package itself: its files, its list of pages and its answer."""
    from overstory import server
    from pydantic_ai import Agent
    from pydantic_ai.models.test import TestModel

    from arbora.webui_host.local_entry import LocalEntry

    assert confirm_page.can_serve_page()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "none")
    monkeypatch.setattr(anonymous, "_ACCESS", None)

    def build() -> Any:
        return server.create_agent_web_app(
            Agent(TestModel()),
            {},
            listener_host="127.0.0.1",
            auth_mode="none",
            local_entry=LocalEntry(40001),
        )

    transport = httpx.ASGITransport(
        app=DecisionsOnly(build), client=("127.0.0.1", 50000)
    )
    origin = "http://127.0.0.1:40001"
    with anonymous.page_served(40001, full=False):
        named = anonymous.how_to_decide("action_approval:x")["console_url"]
        async with httpx.AsyncClient(transport=transport, base_url=origin) as client:
            for path in (named, "/approvals"):
                page = await client.get(path)
                assert page.status_code == 200 and "<html" in page.text, path
                for file in re.findall(r'(?:src|href)="(/[^"]+)"', page.text):
                    assert (await client.get(file)).status_code == 200, file
    anonymous.local_access().close()


async def test_an_interface_that_can_not_start_says_what_to_do() -> None:
    def old() -> Any:
        raise RuntimeError("too old")

    transport = httpx.ASGITransport(app=DecisionsOnly(old))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1"
    ) as client:
        answer = await client.get("/approvals")
    assert answer.status_code == 503 and "--upgrade" in answer.text


async def test_an_interface_that_failed_is_built_again_only_after_a_minute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now, built = [0.0], []
    monkeypatch.setattr(confirm_page, "time", SimpleNamespace(monotonic=lambda: now[0]))

    def build() -> Any:
        built.append(now[0])
        if len(built) == 1:
            raise RuntimeError("not yet")
        return _interface()

    transport = httpx.ASGITransport(app=DecisionsOnly(build))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1"
    ) as client:
        answers = [(await client.get("/approvals")).status_code for _ in range(3)]
        now[0] = 61.0
        answers.append((await client.get("/approvals")).status_code)
    assert answers == [503, 503, 503, 200] and built == [0.0, 61.0]


def test_the_page_is_on_loopback_and_takes_a_free_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with socket.create_server(("127.0.0.1", 0)) as taken:
        port = taken.getsockname()[1]
        monkeypatch.setenv("ARBORA_WEBUI_PORT", str(port))
        with confirm_page.listen() as other:
            host, chosen = other.getsockname()
    assert host == "127.0.0.1" and chosen != port
    with confirm_page.listen() as wanted:
        assert wanted.getsockname() == ("127.0.0.1", port)


def test_the_page_runs_until_arbora_stops(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "none")
    monkeypatch.setattr(anonymous, "_ACCESS", None)
    monkeypatch.setattr(
        confirm_page, "build_web_application", lambda *_: (_interface(), None)
    )
    stop, seen = threading.Event(), []
    waits = "action_approval:x"

    def visit() -> None:
        while "console_url" not in anonymous.how_to_decide(waits):
            stop.wait(0.05)
        page = anonymous.local_access().page
        assert page is not None
        address = f"http://127.0.0.1:{page.port}/console/approve/{waits}"
        seen.append(httpx.get(address, trust_env=False).text)
        stop.set()

    visitor = threading.Thread(target=visit)
    visitor.start()
    confirm_page.run_confirm_page(stop, parts=SimpleNamespace())  # type: ignore[arg-type]
    visitor.join(10)
    assert seen == ["the interface"]
    assert "no page of this arbora runs" in anonymous.how_to_decide(waits)["next_step"]
    anonymous.local_access().close()


@pytest.mark.parametrize(
    ("mode", "installed", "started"),
    [("none", True, ["decisions-page"]), ("none", False, []), ("local", True, [])],
)
def test_it_starts_only_without_sign_in(
    monkeypatch: pytest.MonkeyPatch, mode: str, installed: bool, started: list[str]
) -> None:
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", mode)
    monkeypatch.setattr(composition, "can_serve_page", lambda: installed)
    monkeypatch.setattr(composition, "webui_mcp_delegation_helpers", lambda _: {})
    names: list[str] = []
    supervisor = SimpleNamespace(start_service=lambda name, *_: names.append(name))
    names_of_parts = (
        "action_policies engine verbs browser telemetry host_context".split()
    )
    parts = dict.fromkeys(names_of_parts)
    composition._start_decisions_page(supervisor, None, object(), parts)  # type: ignore[arg-type]
    assert names == started
