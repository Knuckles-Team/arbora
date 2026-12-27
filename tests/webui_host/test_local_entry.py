"""The web page's host learns the local person from arbora."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from types import ModuleType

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


def test_the_real_page_application_serves_no_other_read_without_proof(
    monkeypatch, tmp_path
):
    import dataclasses
    from functools import partial
    from types import SimpleNamespace

    from overstory import server as webui
    from pydantic_ai import Agent
    from pydantic_ai.models.test import TestModel

    from arbora.mcp_server.host_context import build_host_context
    from arbora.security.local_exchange import is_page_read
    from arbora.webui_host.webui_co_service import compose_web_application

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("OVERSTORY_ACCESS_LOG_POLICY", "disabled")
    dist = tmp_path / "overstory" / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html></html>")
    monkeypatch.setattr(webui, "__file__", str(dist.parent / "server.py"))
    # Only the gateway port is inert; register_graph_routes, its middleware and
    # the page application's own routes are the real ones.
    gateway = SimpleNamespace(
        ensure_tools_registered=lambda: None,
        compose_coding_door=lambda app: None,
        mount_rest_routes=lambda app, *, prefix: None,
    )
    host = dataclasses.replace(
        build_host_context(),
        gateway=SimpleNamespace(application=lambda: gateway),
    )
    app = webui.create_agent_web_app(
        Agent(TestModel()),
        {"get_path": lambda value: value},
        listener_host="127.0.0.1",
        auth_mode="none",
        application_composer=partial(compose_web_application, host=host),
    )

    open_gets = {
        route.path
        for route in app.routes
        if "GET" in (getattr(route, "methods", None) or ())
        and is_page_read({"method": "GET", "path": route.path})
    }
    assert open_gets == _OPEN_GETS


def test_the_page_host_hands_the_local_person_to_the_web_interface(secret):

    from arbora.webui_host.person_answers import person_factory_kwargs

    def new(*, local_entry=None): ...

    given = person_factory_kwargs(new, "none", None, port=8080)
    assert isinstance(given["local_entry"], LocalEntry)

    def old(*, person_of=None): ...

    with pytest.raises(RuntimeError, match="Update overstory"):
        person_factory_kwargs(old, "none", None, port=8080)
