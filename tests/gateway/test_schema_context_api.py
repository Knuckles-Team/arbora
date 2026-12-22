"""Tests for the schema-context REST route
(ARBORA-DATA-MARKET-R005, GDM-03; SC-05 in
``specs/data-and-market-projections/test-spec.md``).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from arbora.api.invoke.pipeline import OperationRefused
from arbora.gateway.schema_context_api import register_schema_context_routes

PATH = "/api/graph/schema/context"


def _app(invoke: Any = None) -> FastAPI:
    app = FastAPI()
    application = Mock(invoke_operation=invoke or AsyncMock(return_value={}))
    app.state.host = SimpleNamespace(
        gateway=SimpleNamespace(application=lambda: application)
    )
    register_schema_context_routes(app)
    return app


def _valid_body() -> dict[str, object]:
    return {
        "source_id": "sample_app",
        "schema": "public",
        "object": "customer",
        "intent": "definition",
    }


def test_route_is_registered_exactly_once() -> None:
    schema = _app().openapi()

    matches = [path for path in schema["paths"] if path == PATH]

    assert len(matches) == 1
    assert schema["paths"][PATH].keys() == {"post"}


def test_malformed_body_returns_400() -> None:
    client = TestClient(_app())

    response = client.post(PATH, json=_valid_body() | {"intent": "delete"})

    assert response.status_code == 400


def test_non_object_body_returns_400() -> None:
    client = TestClient(_app())

    response = client.post(PATH, json=["not", "an", "object"])

    assert response.status_code == 400


def test_a_refusal_of_the_operation_maps_to_its_status() -> None:
    """UNAVAILABLE from the served operation is 503 over REST, a scope refusal 403."""

    for code, status in (("UNAVAILABLE", 503), ("SCOPE_REQUIRED", 403)):
        invoke = AsyncMock(side_effect=OperationRefused(code))
        response = TestClient(_app(invoke)).post(PATH, json=_valid_body())
        assert response.status_code == status
        assert response.json()["code"] == code


def test_the_route_invokes_the_served_operation_as_the_caller() -> None:
    invoke = AsyncMock(return_value={"value": {"sentinel": "answer"}})
    response = TestClient(_app(invoke)).post(PATH, json=_valid_body())

    assert response.status_code == 200
    assert response.json()["result"] == {"sentinel": "answer"}
    awaited = invoke.await_args
    assert awaited is not None
    op_id, params = awaited.args
    assert op_id == "schema.context"
    assert params["schema"] == "public" and "request" in awaited.kwargs


def test_register_schema_context_routes_is_idempotent() -> None:
    app = _app()
    before = len(app.routes)

    register_schema_context_routes(app)

    assert len(app.routes) == before


def test_register_schema_context_routes_on_plain_starlette() -> None:
    added: list[dict[str, Any]] = []

    class _PlainApp:
        routes: list[Any] = []

        def add_route(self, path: str, endpoint: Any, methods: list[str]) -> None:
            added.append({"path": path, "methods": methods})

    register_schema_context_routes(_PlainApp(), prefix="/api")

    assert added == [{"path": PATH, "methods": ["POST"]}]
