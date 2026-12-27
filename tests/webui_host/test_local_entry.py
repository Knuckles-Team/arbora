"""The web page's host learns the local person from arbora."""

from __future__ import annotations

import asyncio
import dataclasses
import re
import sys
from dataclasses import dataclass
from functools import partial
from types import ModuleType, SimpleNamespace

import pytest

from arbora.security import anonymous
from arbora.security.local_access import LocalAccess
from arbora.webui_host.local_entry import LocalEntry

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R004.1")


@dataclass
class _Person:
    actor_id: str
    subject: str
    tenant_id: str
    roles: tuple[str, ...]
    human: bool


class _Refused(Exception):
    pass


@pytest.fixture
def secret(monkeypatch, tmp_path):
    people = ModuleType("overstory.people")
    people.Person, people.PersonRefused = _Person, _Refused
    monkeypatch.setitem(sys.modules, "overstory", ModuleType("overstory"))
    monkeypatch.setitem(sys.modules, "overstory.people", people)
    holder = LocalAccess(8080, tmp_path / "access")
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "none")
    monkeypatch.setattr(anonymous, "_ACCESS", holder)
    monkeypatch.setattr(anonymous, "_WIDE_HOSTS", frozenset())
    return holder.secret_path.read_text()


def _scope(*extra):
    return {
        "type": "http",
        "method": "GET",
        "path": "/api/x",
        "client": ("127.0.0.1", 1),
        "headers": [(b"host", b"127.0.0.1:8080"), *extra],
    }


async def test_only_a_request_with_proof_is_the_person(secret):
    with pytest.raises(_Refused) as refused:
        await LocalEntry(8080).person(_scope())
    assert refused.value.args[:2] == (401, "LOCAL_SECRET_REQUIRED")
    assert "arbora open --port 8080" in refused.value.args[2]

    proof = (b"authorization", f"Bearer {secret}".encode())
    person = await LocalEntry(8080).person(_scope(proof))

    assert (person.actor_id, person.human) == ("anonymous", True)
    assert "kg:admin" in person.roles


#: The routes the page listener answers without proof outside the guarded
#: prefixes (the page's static files are a mount): the liveness probes and the
#: description of the API. None reads the person's data.
_OPEN_GETS = {
    "/health",
    "/health/ready",
    "/healthz",
    "/openapi.json",
}


def _page_application(monkeypatch, tmp_path, **options):
    """The page application of the installed interface; only the gateway port is inert.

    ``register_graph_routes``, its middleware and the page's own routes are the real ones.
    """
    from overstory import server as webui
    from pydantic_ai import Agent
    from pydantic_ai.models.test import TestModel

    from arbora.mcp_server.host_context import build_host_context
    from arbora.webui_host.webui_co_service import compose_web_application

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("OVERSTORY_ACCESS_LOG_POLICY", "disabled")
    dist = tmp_path / "overstory" / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html></html>")
    monkeypatch.setattr(webui, "__file__", str(dist.parent / "server.py"))
    gateway = SimpleNamespace(
        ensure_tools_registered=lambda: None,
        compose_coding_door=lambda app: None,
        mount_rest_routes=lambda app, *, prefix: None,
    )
    host = dataclasses.replace(
        build_host_context(),
        gateway=SimpleNamespace(application=lambda: gateway),
    )
    return webui.create_agent_web_app(
        Agent(TestModel()),
        {"get_path": lambda value: value},
        auth_mode="none",
        application_composer=partial(compose_web_application, host=host),
        **{"listener_host": "127.0.0.1", **options},
    )


def test_the_real_page_application_serves_no_other_read_without_proof(
    monkeypatch, tmp_path
):
    from arbora.security.local_exchange import is_page_read

    app = _page_application(monkeypatch, tmp_path)
    open_gets = {
        path
        for kind, method, path in _asked_routes(app.routes)
        if (kind, method) == ("http", "GET")
        and is_page_read({"method": "GET", "path": path})
    }
    assert open_gets == _OPEN_GETS | {"/x"}  # the mount of the page's own files


#: The probes say only that the process lives.
_LIVENESS = {"/health", "/health/ready", "/healthz"}
WIDE = "box.example"


def _asked_routes(routes, prefix=""):
    """``(kind, method, path)`` of every route, with a value in each place of a path."""
    for route in routes:
        included = getattr(route, "effective_candidates", None)
        if included is not None:
            yield from _asked_routes(included(), prefix)
            continue
        named = getattr(getattr(route, "starlette_route", None) or route, "path", "")
        path = prefix + re.sub(r"{[^}]*}", "x", named)
        methods = getattr(route, "methods", None)
        inner = getattr(route, "routes", None)
        if methods:
            yield from (("http", method, path) for method in sorted(methods))
        elif inner:
            yield from _asked_routes(inner, path)
        elif "WebSocketRoute" in repr(route):
            yield "websocket", "GET", path
        else:  # a mount of files or of an application without a list
            yield "http", "GET", path.rstrip("/") + "/x"


async def _first_answer(app, kind, method, path, *extra):
    """The status that the application answers with, before any of its content."""
    scope = {
        "type": kind,
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "scheme": {"http": "http", "websocket": "ws"}[kind],
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "subprotocols": [],
        "client": ("10.0.0.9", 40000),
        "server": (WIDE, 8080),
        "headers": [(b"host", f"{WIDE}:8080".encode()), *extra],
        "state": {},
    }
    asked = [{"type": "websocket.connect"}] if kind == "websocket" else []
    answered = asyncio.get_running_loop().create_future()

    async def receive():
        if asked:
            return asked.pop()
        if kind == "http":
            return {"type": "http.request", "body": b"{}", "more_body": False}
        return await asyncio.Future()

    async def send(message):
        if answered.done():
            return
        if message["type"] == "websocket.close":
            answered.set_result(message.get("code"))
        elif message["type"].endswith("response.start"):
            answered.set_result(message["status"])
        elif message["type"] in {"websocket.send", "http.response.body"}:
            answered.set_result("content")

    call = asyncio.ensure_future(app(scope, receive, send))
    try:
        await asyncio.wait({call, answered}, timeout=10, return_when="FIRST_COMPLETED")
        return answered.result() if answered.done() else "no answer"
    finally:
        call.cancel()
        await asyncio.gather(call, return_exceptions=True)


@pytest.mark.spec("ARBORA-IDENTITY-R004.7.3")
async def test_every_route_of_a_page_beyond_this_computer_asks_for_the_secret(
    monkeypatch, tmp_path
):
    """Streams, sockets and changes too, and with a listed Host and a wrong secret."""
    from arbora.webui_host.connect_shell import ConnectShell

    holder = LocalAccess(8080, tmp_path / "access")
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "none")
    monkeypatch.setattr(anonymous, "_ACCESS", holder)
    monkeypatch.setattr(anonymous, "_WIDE_HOSTS", frozenset({f"{WIDE}:8080"}))
    wide = {"listener_host": "0.0.0.0", "local_entry": LocalEntry(8080)}
    with pytest.raises(RuntimeError, match="requires ALLOWED_HOSTS"):
        _page_application(monkeypatch, tmp_path / "unnamed", **wide)
    monkeypatch.setenv("ALLOWED_HOSTS", WIDE)
    app = _page_application(monkeypatch, tmp_path, **wide)
    shell = ConnectShell(app)
    routes = set(_asked_routes(app.routes))
    assert len(routes) > 30 and {kind for kind, *_ in routes} == {"http", "websocket"}
    wrong = (b"authorization", b"Bearer " + b"0" * 64)
    answered = set()
    for proof in ((), (wrong,)):
        for kind, method, path in sorted(routes):
            status = await _first_answer(shell, kind, method, path, *proof)
            # 403 would say that the Host is wrong, and nothing about the secret.
            if status not in {401, 4401}:
                answered.add((method, path, status))
    assert {path for _, path, _ in answered} == _LIVENESS, answered
    right = (b"authorization", f"Bearer {holder.secret_path.read_text()}".encode())
    known = await _first_answer(shell, "http", "GET", "/api/chats", right)
    assert known not in {401, 403}, known


def test_the_page_host_hands_the_local_person_to_the_web_interface(secret):

    from arbora.webui_host.person_answers import person_factory_kwargs

    def new(*, local_entry=None): ...

    given = person_factory_kwargs(new, "none", None, port=8080)
    assert isinstance(given["local_entry"], LocalEntry)

    def old(*, person_of=None): ...

    with pytest.raises(RuntimeError, match="Update overstory"):
        person_factory_kwargs(old, "none", None, port=8080)
