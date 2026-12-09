"""The served projection hot path: console, HTTP route, run and attribution.

L3: these tests enter at the real console entry and the served HTTP route and
observe the projection through the wired call site — the registry's
``catalog.projection.list`` op, its handler, the projection core and the served
fleet reads they compose. A unit test of an unreachable function does not prove
this rollup, so every assertion here drives the served stack.

The catalog universe is part of each test's declared scope: ``state.items`` is
the mutable universe a test drives, and the empty-universe rule holds — a test
that asserts a listing over no items fails, and a scope-less caller makes zero
catalog calls.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from arbora.client import tools_cli
from arbora.client.http import HttpTransport
from tests.api._catalog_projection_support import (
    caller_for,
    projection_harness,
    prompt_item,
    resource_item,
    served_app,
    session_caller_for,
    tool_item,
)
from tests.client._stub_transport import identity_reader

# spec: ARBORA-CATALOG-PROJECTION-R001
# spec: ARBORA-CATALOG-PROJECTION-R005
# spec: ARBORA-CATALOG-PROJECTION-R007.3

BASE_URL = "http://served"
TOKEN = "fixture-token"  # sanitizer:ignore - synthetic fixture bearer for the served-app test, never authenticates

#: The declared universe of the rollup test: two members serving one prompt,
#: two tools and one resource between them.
UNIVERSE = (
    tool_item("alpha", "read"),
    tool_item("beta", "write"),
    prompt_item("alpha", "greet"),
    resource_item("beta", "doc"),
)
#: The one namespace the projection answers for that universe, in (member, kind,
#: name) order.
ONE_NAMESPACE = [
    "alpha/prompt/greet",
    "alpha/tool/read",
    "beta/resource/doc",
    "beta/tool/write",
]


def _post(
    app: Any, path: str, body: dict[str, Any], headers: dict[str, str] | None = None
) -> httpx.Response:
    """Drive one served HTTP request through the app in its own event loop."""

    async def drive() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=BASE_URL
        ) as http:
            return await http.post(
                path,
                json=body,
                headers=headers
                if headers is not None
                else {"Authorization": f"Bearer {TOKEN}"},
            )

    return asyncio.run(drive())


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R001")
def test_console_and_http_share_one_projection(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The console entry and the served route observe one listing.

    The hot path enters at the real console entry (:func:`arbora.client.tools_cli.main`,
    joined at ``arbora/console.py``) and at the served HTTP route, and both
    resolve to the one served operation ``catalog.projection.list``. One
    namespace, one scope story and one audit story fall out of that single
    wired call site.
    """
    state = asyncio.run(projection_harness(list(UNIVERSE)))
    app = served_app(state)

    # The served HTTP route lists the namespace.
    http = _post(app, "/api/v1/ops/catalog.projection.list", {"limit": 50})
    assert http.status_code == 200, http.text
    http_paths = [row["path"] for row in http.json()["result"]["value"]["items"]]

    # The console entry lists the same namespace over the same served app,
    # through the real client transport and its registry-digest check.
    transport = HttpTransport(BASE_URL, TOKEN, transport=httpx.ASGITransport(app=app))
    identity = identity_reader({"ARBORA_URL": BASE_URL, "ARBORA_TOKEN": TOKEN})
    assert tools_cli.main(["list", "--json"], transport=transport, read=identity) == 0
    console_paths = [
        row["path"]
        for row in json.loads(capsys.readouterr().out)["result"]["value"]["items"]
    ]

    # One namespace: the console and the HTTP route project one listing.
    assert http_paths == console_paths
    assert http_paths == ONE_NAMESPACE

    # One scope story: the one served op declares the discovery scope, and a
    # caller without it is refused by the same route — no second scope story.
    op = state.services.registry.get("catalog.projection.list")
    assert op is not None
    assert "mcp:discover" in op.scopes
    scopeless_state = asyncio.run(projection_harness(list(UNIVERSE)))
    scopeless_app = served_app(scopeless_state, caller_for(scopes=(), session=None))
    denied = _post(scopeless_app, "/api/v1/ops/catalog.projection.list", {"limit": 50})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "SCOPE_REQUIRED"
    assert scopeless_state.dispatches == []

    # One audit story: both listings entered through the one invoke pipeline
    # under the caller's request identity, and the same served op served both.
    assert "catalog.projection.list" in state.dispatches
    assert state.dispatch_callers
    assert set(state.dispatch_callers) == {state.caller.request_id}


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R005")
def test_run_carries_the_caller_credential() -> None:
    """The run seam enters through ``fleet.call`` carrying the caller's credential.

    ``arbora tools run`` invokes one tool through the served single-tool
    invocation operation. The served run admits the call with the caller's
    verified session and carries the caller's credential (principal, tenant) to
    the child; the CLI adds no second invocation path.
    """
    # Universe: one invocable tool on member ``m``.
    state = asyncio.run(projection_harness([tool_item("m", "alpha")]))
    caller = session_caller_for(principal="alice", tenant="tenant")
    app = served_app(state, caller)

    resp = _post(
        app,
        "/api/v1/ops/fleet.call",
        {"server": "m", "tool": "alpha", "arguments": {"q": "1"}},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True

    # The run entered through the served single-tool invocation operation and
    # carried the caller's credential to the child.
    assert state.child_calls == [("m", "alpha", {"q": "1"})]
    assert state.last_caller.principal == "alice"
    assert state.last_caller.tenant == "tenant"

    # The served result passes through unchanged; the run reshapes nothing.
    value = resp.json()["result"]["value"]
    assert value["content"][0]["text"] == "ok"


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R007.3")
def test_every_projection_interaction_is_attributable() -> None:
    """Every projection interaction enters the one pipeline and is attributed.

    The run interaction records an audit event (``fleet.call`` declares
    ``AuditClass.EVENT``); the read interactions carry the caller's request
    identity through the pipeline; and a denied scope makes zero catalog calls.
    The projection adds no second audit path.
    """
    # Universe: one invocable tool on member ``m``.
    state = asyncio.run(projection_harness([tool_item("m", "alpha")]))
    caller = session_caller_for(principal="alice", tenant="tenant")
    app = served_app(state, caller)

    # The run interaction records an audit event.
    run = _post(
        app,
        "/api/v1/ops/fleet.call",
        {"server": "m", "tool": "alpha", "arguments": {}},
    )
    assert run.status_code == 200, run.text
    assert state.services.audit_write.await_count >= 1

    # The read interactions carry the request identity.
    read = _post(app, "/api/v1/ops/catalog.projection.list", {"limit": 50})
    assert read.status_code == 200, read.text
    assert caller.request_id in state.dispatch_callers

    # A denied scope makes zero catalog calls: the refusal precedes dispatch.
    denied_state = asyncio.run(projection_harness([tool_item("m", "alpha")]))
    denied_app = served_app(denied_state, caller_for(scopes=(), session=None))
    denied = _post(denied_app, "/api/v1/ops/catalog.projection.list", {"limit": 50})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "SCOPE_REQUIRED"
    assert denied_state.dispatches == []
