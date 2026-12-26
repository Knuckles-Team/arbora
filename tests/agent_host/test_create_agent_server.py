"""The host of a connector's interface serves its health and no agent protocol."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from arbora.agent_host import build_agent_host_app


def _client() -> TestClient:
    app = build_agent_host_app(
        graph="stub-graph",
        graph_config={"valid_domains": []},
        name="Stub Connector Agent",
    )
    return TestClient(app)


def test_health() -> None:
    response = _client().get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_the_host_has_no_address_of_its_own_for_agents() -> None:
    """Agents run in arbora, with a person, limits and a record (ARBORA-A2A-R042.1)."""
    client = _client()
    assert client.get("/.well-known/agent-card.json").status_code == 404
    assert client.post("/a2a", json={}).status_code == 404


# ---- terminal-mode HTTP in a supervised thread (ARBORA-HOST-R009.2) ----

import threading  # noqa: E402
from pathlib import Path  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402

from arbora.agent_host import create_agent_server  # noqa: E402
from arbora.agent_host.terminal_http import (  # noqa: E402
    HTTP_THREAD_NAME,
    HostLaunchRefused,
    TerminalHttpHosts,
)
from arbora.mcp_server.composition import CoServiceSupervisor  # noqa: E402
from tests.agent_host._terminal_owner import (  # noqa: E402
    launch_arguments,
    terminal_owner,
)


@pytest.mark.spec("ARBORA-HOST-R009.2")
def test_terminal_mode_serves_http_in_distinct_thread(tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    def client(host: Any, admitted: Any) -> None:
        seen["host"] = host
        seen["authority"] = admitted.runtime.engine
        seen["foreground"] = threading.current_thread().name
        seen["health"] = httpx.get(f"{host.endpoint}/health").json()
        seen["threads"] = sorted(
            t.name for t in threading.enumerate() if t.name == HTTP_THREAD_NAME
        )

    owner = terminal_owner(tmp_path, client, CoServiceSupervisor())
    create_agent_server(**launch_arguments(owner))
    host = seen["host"]
    assert seen["health"] == {"status": "ok"}
    assert host.ready is True and host.thread_name == HTTP_THREAD_NAME
    assert host.thread_id != threading.get_ident()
    assert seen["foreground"] != HTTP_THREAD_NAME
    assert seen["threads"] == [HTTP_THREAD_NAME]
    assert host.authority == f"authority:{id(seen['authority']):x}"
    assert not any(t.name == HTTP_THREAD_NAME for t in threading.enumerate())


@pytest.mark.spec("ARBORA-HOST-R009.2")
def test_terminal_launch_refusals_carry_their_codes() -> None:
    supervisor = CoServiceSupervisor()
    hosts = TerminalHttpHosts(supervisor)

    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            await receive()
            await send({"type": "lifespan.startup.complete"})
            await receive()
            await send({"type": "lifespan.shutdown.complete"})

    session = object()
    with pytest.raises(HostLaunchRefused) as absent:
        hosts.start(
            host_instance="h0",
            authority=None,
            app=app,
            session=session,
            bind_host="127.0.0.1",
            port=0,
        )
    assert absent.value.code == "HOST_AUTHORITY_ABSENT"
    first = hosts.start(
        host_instance="h1",
        authority=object(),
        app=app,
        session=session,
        bind_host="127.0.0.1",
        port=0,
    )
    try:
        with pytest.raises(HostLaunchRefused) as duplicate:
            hosts.start(
                host_instance="h1",
                authority=object(),
                app=app,
                session=session,
                bind_host="127.0.0.1",
                port=0,
            )
        assert duplicate.value.code == "HOST_DUPLICATE_INSTANCE"
        taken = int(first.endpoint.rsplit(":", 1)[1])
        with pytest.raises(HostLaunchRefused) as bind:
            hosts.start(
                host_instance="h2",
                authority=object(),
                app=app,
                session=session,
                bind_host="127.0.0.1",
                port=taken,
            )
        assert bind.value.code == "HOST_BIND_FAILED"
        assert supervisor.running() == (f"{HTTP_THREAD_NAME}:h1",)
    finally:
        assert hosts.stop("h1") is True
