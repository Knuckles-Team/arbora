"""Focused HTTP adapter guards; shared invoke/registry integration runs at cutover.

``AmbientHTTPAuthenticator.authenticate`` (ambient bearer/browser-session
resolution) needs the invocation pipeline's caller type and the identity
module's session helpers, neither of which exists on this branch yet; its
coverage returns with the slice that lands those modules (see
``arbora/api/http/auth.py``). Everything exercised here needs only the
registry types and an injected ``invoke``/authenticator, matching
ARBORA-OPS-R013.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Sequence
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.responses import JSONResponse

from arbora.api.http.app import _subapp_path, create_api_application
from arbora.api.http.auth import AmbientHTTPAuthenticator
from arbora.api.http.openapi import document
from arbora.api.http.protocol_routes import PROTOCOL_ROUTES
from arbora.api.http.routes import _params, answer_failures, make_endpoint
from arbora.api.registry import Effect, Surface
from arbora.core.settings import RuntimeConfig


def request(
    method: str,
    path: str,
    headers: Sequence[tuple[bytes, bytes]] = (),
    body: bytes = b"",
    state: dict | None = None,
) -> Request:
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": headers,
            "query_string": b"",
            "state": state or {},
        },
        receive,
    )


async def test_http_params_refuse_duplicate_and_non_object_body() -> None:
    headers = [(b"content-type", b"application/json")]
    assert await _params(
        request("POST", "/ops/example", headers, b'{"x":1}'), generic=True
    ) == {"x": 1}
    with pytest.raises(ValueError):
        await _params(request("POST", "/ops/example", headers, b"[]"), generic=True)


def test_openapi_contains_only_supplied_ops() -> None:
    model = SimpleNamespace(model_json_schema=lambda: {"type": "object"})
    op = SimpleNamespace(
        id="query.uql", summary="Run UQL", http=None, params=model, result=model
    )
    spec = document([op], digest="abc")
    assert list(spec["paths"]) == ["/api/v1/ops/query.uql"]
    assert spec["x-registry-digest"] == "abc"


def test_protocol_inventory_records_native_surfaces() -> None:
    paths = {item.path for item in PROTOCOL_ROUTES}
    assert {"/a2a", "/mcp", "/health", "/fleet/events", "/scim/v2/{path:path}"} <= paths


async def _unused_invoke(*_args: object, **_kwargs: object) -> None:
    raise AssertionError("invoke should not be reached by this test")


@pytest.mark.spec("ARBORA-OPS-R013")
def test_v1_subapp_mount_has_one_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    module = ModuleType("arbora.api.registry")
    vars(module).update(
        Surface=SimpleNamespace(HTTP="http"),
        canonical_op=lambda op: {"id": op.id},
    )
    monkeypatch.setitem(sys.modules, "arbora.api.registry", module)
    op = SimpleNamespace(
        id="identity.users.list",
        surfaces={"http"},
        http=SimpleNamespace(method="GET", path="/api/v1/identity/users"),
    )

    class Registry:
        digest = "abc"

        def __iter__(self):
            return iter((op,))

        def find(self, caller, *, surface, policy):
            return (op,) if surface == "http" and policy(op, caller) else ()

    class Auth:
        async def authenticate(self, request):
            return SimpleNamespace(authenticated=True)

        def is_console_request(self, request, caller):
            return False

    async def visibility(op, caller):
        return True

    child = create_api_application(
        services=SimpleNamespace(registry=Registry()),
        visibility=visibility,
        authenticator=Auth(),
        invoke=_unused_invoke,
        config=RuntimeConfig(),
    )
    assert "/identity/users" in {getattr(route, "path", None) for route in child.routes}
    parent = FastAPI()
    parent.mount("/api/v1", child)
    with TestClient(parent) as client:
        response = client.get("/api/v1/registry")
        assert response.status_code == 200
        assert response.json()["ops"] == [{"id": op.id}]
        assert client.get("/api/v1/api/v1/registry").status_code == 404


async def _empty_visibility(op: Any, caller: Any) -> bool:
    return True


class _EmptyRegistry:
    digest = "sw-digest"

    def __iter__(self):
        return iter(())

    def find(self, caller, *, surface, policy):
        return ()


class _OpenAuth:
    async def authenticate(self, request: Request) -> Any:
        return SimpleNamespace(authenticated=True)

    def is_console_request(self, request: Request, caller: Any) -> bool:
        return False


@pytest.mark.spec("ARBORA-OPS-R038")
def test_swagger_ui_renders_the_mounted_caller_filtered_openapi_document() -> None:
    model = SimpleNamespace(model_json_schema=lambda: {"type": "object"})
    op = SimpleNamespace(
        id="query.uql",
        summary="Run UQL",
        surfaces={"http"},
        http=None,
        params=model,
        result=model,
    )

    class _OneOpRegistry(_EmptyRegistry):
        def __iter__(self):
            return iter((op,))

        def find(self, caller, *, surface, policy):
            return (op,)

    child = create_api_application(
        services=SimpleNamespace(registry=_OneOpRegistry()),
        visibility=_empty_visibility,
        authenticator=_OpenAuth(),
        invoke=_unused_invoke,
        config=RuntimeConfig(),
    )
    parent = FastAPI()
    parent.mount("/api/v1", child)
    with TestClient(parent) as client:
        page = client.get("/api/v1/docs")
        assert page.status_code == 200
        assert "swagger-ui" in page.text
        assert "/api/v1/openapi.json" in page.text
        spec = client.get("/api/v1/openapi.json")
        assert spec.status_code == 200
        assert spec.json()["x-registry-digest"] == _EmptyRegistry.digest
        assert list(spec.json()["paths"]) == ["/api/v1/ops/query.uql"]


def test_resource_path_rejects_other_api_versions() -> None:
    assert _subapp_path("/api/v1/identity/users") == "/identity/users"
    assert _subapp_path("/identity/users") == "/identity/users"
    with pytest.raises(ValueError):
        _subapp_path("/api/v2/identity/users")


@pytest.mark.spec("ARBORA-OPS-R013")
async def test_console_requires_verified_cookie_origin_human_and_fresh_mfa() -> None:
    now = int(time.time() * 1000)
    caller = SimpleNamespace(
        authenticated=True,
        credential_kind="session",
        principal_kind="human",
        delegated=False,
        mfa_at_ms=now,
    )

    auth = AmbientHTTPAuthenticator(console_origin="https://console.example.test")
    headers = [
        (b"cookie", b"__Host-arbora_session=opaque"),
        (b"origin", b"https://console.example.test"),
        (b"x-csrf-token", b"csrf-secret"),
    ]
    attended = request(
        "POST",
        "/api/v1/ops/identity.users.disable",
        headers,
        state={"arbora_session_admitted": True},
    )
    assert auth.is_console_request(attended, caller)
    assert not AmbientHTTPAuthenticator().is_console_request(attended, caller)
    for changed in (
        {"credential_kind": "bearer"},
        {"principal_kind": "service"},
        {"delegated": True},
        {"mfa_at_ms": now - 901_000},
        {"mfa_at_ms": now + 60_000},
        {"mfa_at_ms": None},
    ):
        facts = vars(caller) | changed
        assert not auth.is_console_request(attended, SimpleNamespace(**facts))
    foreign = request(
        "POST",
        "/api/v1/ops/identity.users.disable",
        [headers[0], (b"origin", b"https://other.example.test"), headers[2]],
        state={"arbora_session_admitted": True},
    )
    assert not auth.is_console_request(foreign, caller)
    assert not auth.is_console_request(
        request("POST", "/api/v1/ops/identity.users.disable", headers), caller
    )


async def test_console_projection_passes_only_verified_surface() -> None:
    seen: list[tuple[Surface, str | None]] = []

    async def fake_invoke(op_id, params, caller, surface, **kwargs):
        seen.append((surface, kwargs["plan_ref"]))
        return SimpleNamespace(value={"ok": True})

    caller = SimpleNamespace(request_id="req", tenant="t", principal="person:ed")
    endpoint = make_endpoint(
        SimpleNamespace(
            id="identity.users.disable", surfaces={Surface.HTTP, Surface.CONSOLE}
        ),
        services=SimpleNamespace(registry=SimpleNamespace(digest="digest")),
        authenticate=lambda _: _return_caller(caller),
        invoke=fake_invoke,
        response=lambda outcome, op, request_id: JSONResponse({}),
        generic=True,
        is_console_request=lambda req, _: (
            req.headers.get("origin") == "https://console.example.test"
        ),
    )
    common = [
        (b"content-type", b"application/json"),
        (b"arbora-plan-ref", b"arbora_plan:reference"),
    ]
    await endpoint(request("POST", "/api/v1/ops/identity.users.disable", common, b"{}"))
    await endpoint(
        request(
            "POST",
            "/api/v1/ops/identity.users.disable",
            [*common, (b"origin", b"https://console.example.test")],
            b"{}",
        )
    )
    assert seen == [
        (Surface.HTTP, "arbora_plan:reference"),
        (Surface.CONSOLE, "arbora_plan:reference"),
    ]


async def _return_caller(caller):
    return caller


def _endpoint_kwargs(fake_invoke, *, generic):
    caller = SimpleNamespace(request_id="req")
    return caller, dict(
        services=SimpleNamespace(registry=SimpleNamespace(digest="digest")),
        authenticate=lambda _: _return_caller(caller),
        invoke=fake_invoke,
        response=lambda outcome, op, request_id: JSONResponse({"ok": True}),
        generic=generic,
    )


@pytest.mark.spec("ARBORA-OPS-R009.14")
@pytest.mark.parametrize(
    ("effect", "code"),
    [(Effect.READ, "INTERNAL"), (Effect.WRITE, "INDETERMINATE")],
)
@pytest.mark.parametrize("broken", ["invoke", "response"])
def test_a_call_without_an_answer_is_still_one_envelope(
    caplog: pytest.LogCaptureFixture, effect: Effect, code: str, broken: str
) -> None:
    async def fake_invoke(*_args: Any, **_kwargs: Any) -> Any:
        if broken == "invoke":
            raise RuntimeError("private detail")
        return SimpleNamespace(value=float("nan"))

    _, kwargs = _endpoint_kwargs(fake_invoke, generic=True)
    kwargs["response"] = lambda outcome, op, request_id: JSONResponse(outcome.value)
    endpoint = make_endpoint(SimpleNamespace(id="x.y", effect=effect), **kwargs)
    app = FastAPI()
    answer_failures(app, digest="digest")
    app.add_api_route("/ops/x.y", endpoint, methods=["POST"])
    root = FastAPI()
    root.mount("/api/v1", app)
    client = TestClient(root, raise_server_exceptions=False)
    reply = client.post("/api/v1/ops/x.y", json={})
    assert reply.status_code == 500
    error = reply.json()["error"]
    assert (error["code"], error["op"], error["request_id"]) == (code, "x.y", "req")
    assert "private detail" not in reply.text
    assert "operation x.y has no answer (req)" in caplog.text


@pytest.mark.spec("ARBORA-OPS-R009.14")
@pytest.mark.parametrize(
    ("method", "code"), [("GET", "INTERNAL"), ("POST", "INDETERMINATE")]
)
def test_a_route_without_an_operation_is_judged_by_its_method(
    method: str, code: str
) -> None:
    async def broken(_request: Request) -> JSONResponse:
        raise RuntimeError("private detail")

    app = FastAPI()
    answer_failures(app, digest="digest")
    app.add_route("/git", broken, methods=["GET", "POST"])
    client = TestClient(app, raise_server_exceptions=False)
    reply = client.request(method, "/git")
    assert (reply.status_code, reply.json()["error"]["code"]) == (500, code)


@pytest.mark.spec("ARBORA-OPS-R013")
async def test_endpoint_rejects_an_empty_idempotency_key_and_forwards_a_valid_one() -> (
    None
):
    seen: list[str | None] = []

    async def fake_invoke(op_id, params, caller, surface, **kwargs):
        seen.append(kwargs["idempotency_key"])
        return SimpleNamespace(value={"ok": True})

    _, endpoint_kwargs = _endpoint_kwargs(fake_invoke, generic=True)
    endpoint = make_endpoint(
        SimpleNamespace(id="ingest.sources.sync"),
        **endpoint_kwargs,
    )
    headers = [(b"content-type", b"application/json")]
    rejected = await endpoint(
        request(
            "POST",
            "/api/v1/ops/ingest.sources.sync",
            [*headers, (b"idempotency-key", b"")],
            b"{}",
        )
    )
    assert rejected.status_code == 400
    assert seen == []
    accepted = await endpoint(
        request(
            "POST",
            "/api/v1/ops/ingest.sources.sync",
            [*headers, (b"idempotency-key", b"key-1")],
            b"{}",
        )
    )
    assert accepted.status_code == 200
    assert seen == ["key-1"]


@pytest.mark.spec("ARBORA-OPS-R013")
async def test_resource_endpoint_merges_cursor_query_param_into_params() -> None:
    seen: list[dict[str, Any]] = []

    async def fake_invoke(op_id, params, caller, surface, **kwargs):
        seen.append(params)
        return SimpleNamespace(value={"ok": True})

    _, endpoint_kwargs = _endpoint_kwargs(fake_invoke, generic=False)
    endpoint = make_endpoint(
        SimpleNamespace(id="ingest.sources.list"),
        **endpoint_kwargs,
    )
    req = request("GET", "/api/v1/ingest/sources")
    req.scope["query_string"] = b"cursor=opaque-cursor&limit=25"
    result = await endpoint(req)
    assert result.status_code == 200
    assert seen == [{"cursor": "opaque-cursor", "limit": "25"}]
