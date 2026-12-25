"""ARBORA-HOST-R019: Arbora serves the dashboard REST reads and stream.

overstory composes its ``/api`` surface from Arbora. These tests prove the
routes the frontend calls are mounted, answer with the aggregator's data, and
that ``/ws/dashboard`` accepts a handshake and streams snapshot/update frames.
No live engine or services: the aggregator and daemon are replaced by fakes.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arbora.core.settings import RuntimeConfig
from arbora.gateway import dashboard_api
from arbora.gateway.models import DashboardLayout, WidgetData, WidgetStatus
from arbora.gateway.state import GatewayState
from arbora.observability.state import build_health_state

_GATEWAY = GatewayState()


@pytest.fixture(autouse=True)
def _reset_gateway() -> None:
    _GATEWAY.application_slot.set(None)
    _GATEWAY.aggregator.set(None)


def _app() -> FastAPI:
    app = FastAPI()
    app.state.host = SimpleNamespace(
        gateway=_GATEWAY,
        observability=SimpleNamespace(health=build_health_state()),
        config=RuntimeConfig(),
    )
    return app


FRONTEND_PATHS = (
    "/api/dashboard/full",
    "/api/dashboard/health",
    "/api/dashboard/daemon/status",
    "/api/dashboard/daemon/shards",
)


class _UnservedPort:
    """The application port members that the fakes below never serve."""

    def decide_approval(self, approval_id: str, decision: str) -> dict[str, str]:
        raise AssertionError("this fake decides no approvals")

    def ensure_tools_registered(self) -> None:
        raise AssertionError("this fake registers no tools")

    def mount_rest_routes(self, app: Any, *, prefix: str) -> None:
        raise AssertionError("this fake mounts no routes")

    def remote_oauth_grant_bindings(self, actor: Any) -> Sequence[Any]:
        raise AssertionError("this fake holds no grant bindings")


class _ServedApplication(_UnservedPort):
    """A gateway application that answers served ingest operations."""

    def __init__(self, refuse: str | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any], str | None]] = []
        self.refuse = refuse

    async def execute_tool(self, tool: str, /, **kwargs: Any) -> Any:
        raise AssertionError("this fake serves operations, not tools")

    def engine(self) -> Any:
        raise AssertionError("this fake has no engine")

    async def invoke_operation(
        self,
        op_id: str,
        params: Mapping[str, Any],
        /,
        *,
        request: Any,
        idempotency_key: str | None = None,
        plan_ref: str | None = None,
    ) -> Any:
        from arbora.api.invoke.pipeline import OperationRefused

        self.calls.append((op_id, dict(params), idempotency_key))
        if self.refuse is not None:
            raise OperationRefused(self.refuse)
        if op_id == "ingest.sources.list":
            return {"value": {"sources": [{"source_id": "a/x"}, {"source_id": "b/y"}]}}
        if op_id == "ingest.sources.status":
            return {"value": {"source_id": params["source_id"], "last_job_id": "job-9"}}
        return {"value": {"job_id": "job-1", "source_id": params["source_id"]}}


class _FakeAggregator:
    def __init__(self) -> None:
        self.fetched: list[str] = []

    def get_layout(self) -> DashboardLayout:
        return DashboardLayout()

    def save_layout(self, layout: DashboardLayout) -> None:
        self.fetched.append("save_layout")

    async def fetch_all(self, read: Any) -> dict[str, WidgetData]:
        return {"alpha": self._widget("alpha"), "beta": self._widget("beta")}

    async def fetch_one(self, service_id: str, read: Any) -> WidgetData:
        self.fetched.append(service_id)
        return self._widget(service_id)

    @staticmethod
    def _widget(service_id: str) -> WidgetData:
        return WidgetData(fields={"id": service_id}, status=WidgetStatus.OK)


@pytest.fixture
def aggregator(monkeypatch: pytest.MonkeyPatch) -> _FakeAggregator:
    fake = _FakeAggregator()
    _GATEWAY.aggregator.set(fake)
    monkeypatch.setattr(dashboard_api, "_WS_PUSH_INTERVAL_SECONDS", 0.05)
    return fake


@pytest.fixture
def client(aggregator: _FakeAggregator) -> TestClient:
    app = _app()
    dashboard_api.register_dashboard_routes(app)
    return TestClient(app)


@pytest.mark.spec("ARBORA-HOST-R019")
def test_frontend_dashboard_paths_are_mounted() -> None:
    app = _app()
    dashboard_api.register_dashboard_routes(app)
    paths = set(app.openapi()["paths"])

    assert set(FRONTEND_PATHS) <= paths
    assert any(getattr(route, "path", None) == "/ws/dashboard" for route in app.routes)


def test_registration_is_idempotent_for_the_websocket_route() -> None:
    app = _app()
    dashboard_api.register_dashboard_routes(app)
    dashboard_api.register_dashboard_routes(app)

    ws_routes = [r for r in app.routes if getattr(r, "path", None) == "/ws/dashboard"]
    assert len(ws_routes) == 1


def test_graph_routes_compose_the_dashboard_surface() -> None:
    """register_graph_routes is the composer overstory calls."""
    import inspect

    from arbora.gateway import graph_api

    source = inspect.getsource(graph_api.register_graph_routes)
    assert "register_dashboard_routes(app, prefix=prefix)" in source


def test_full_returns_layout_and_data(client: TestClient) -> None:
    response = client.get("/api/dashboard/full")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"layout", "data"}
    assert set(body["data"]) == {"alpha", "beta"}


@pytest.mark.spec("ARBORA-OPS-R039.3")
def test_health_is_served_without_capabilities(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arbora.observability import runtime_health

    async def _report(_health) -> dict[str, Any]:
        return {"status": "ok"}

    monkeypatch.setattr(runtime_health, "collect_health_async", _report)

    response = client.get("/api/dashboard/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.spec("ARBORA-HOST-R008.1007.1")
def test_health_answers_within_its_wall_bound(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gateway liveness twin answers within its wall bound: an overrunning
    collection reads unhealthy in the body; the liveness status stays 200."""
    import time

    from arbora.observability import runtime_health

    def overrunning(_health):
        time.sleep(2.0)
        return {"status": "ok"}

    monkeypatch.setattr(runtime_health, "collect_health", overrunning)
    monkeypatch.setattr(runtime_health, "COLLECTION_WALL_TIMEOUT_S", 0.25)
    started = time.monotonic()
    response = client.get("/api/dashboard/health")
    elapsed = time.monotonic() - started
    assert elapsed < 5.0
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "unhealthy"
    assert body["checks"][0]["name"] == "collection"
    assert "wall bound" in body["checks"][0]["reason"]


def test_unknown_service_id_shape_is_404(client: TestClient) -> None:
    assert client.get("/api/dashboard/data/..%2Fetc").status_code == 404


def test_websocket_streams_snapshot_then_scoped_update(
    client: TestClient, aggregator: _FakeAggregator
) -> None:
    with client.websocket_connect("/ws/dashboard") as ws:
        snapshot = ws.receive_json()
        ws.send_text('{"type": "subscribe", "widget_ids": ["beta"]}')
        update = ws.receive_json()

    assert snapshot["type"] == "snapshot"
    assert snapshot["sequence"] == 1
    assert set(snapshot["data"]) == {"alpha", "beta"}
    assert update["type"] == "update"
    assert update["stream_id"] == snapshot["stream_id"]
    assert update["sequence"] == 2
    assert set(update["data"]) == {"beta"}
    assert aggregator.fetched == ["beta"]


@pytest.mark.parametrize(
    "raw",
    ["not json", "[]", '{"type": "other"}', '{"type": "subscribe", "widget_ids": 1}'],
)
def test_malformed_subscription_is_ignored(raw: str) -> None:
    assert dashboard_api.parsed_widget_subscription(raw) is None


def test_subscription_drops_non_string_ids() -> None:
    raw = '{"type": "subscribe", "widget_ids": ["a", 2, "b"]}'
    assert dashboard_api.parsed_widget_subscription(raw) == {"a", "b"}


def _claims_client(
    monkeypatch: pytest.MonkeyPatch, capabilities: set[str]
) -> TestClient:
    """The dashboard app with caller claims taken from a header.

    ``x-caller: key`` is an API-key caller; ``x-caller: user`` holds the
    capabilities the identity mapping yields (replaced here).
    """
    from starlette.middleware.base import BaseHTTPMiddleware

    from arbora.security import identity

    monkeypatch.setattr(
        identity, "base_capabilities", lambda _identity, _map: set(capabilities)
    )
    app = _app()

    class Claims(BaseHTTPMiddleware):
        async def dispatch(self, request: Any, call_next: Any) -> Any:
            kind = request.headers.get("x-caller", "user")
            request.state.user_claims = {
                "sub": "person:one",
                "auth_type": "api_key" if kind == "key" else "oidc",
            }
            return await call_next(request)

    app.add_middleware(Claims)
    dashboard_api.register_dashboard_routes(app)
    return TestClient(app, raise_server_exceptions=False)


WRITE_ROUTES = (
    ("PUT", "/api/dashboard/layout"),
    ("POST", "/api/dashboard/daemon/start"),
    ("POST", "/api/dashboard/hydrate"),
    ("POST", "/api/dashboard/hydrate/github"),
)


def _write(client: TestClient, method: str, path: str, **headers: str) -> Any:
    body = DashboardLayout().model_dump(mode="json") if method == "PUT" else None
    return client.request(method, path, json=body, headers=headers)


@pytest.mark.spec("ARBORA-OPS-R039.2")
def test_write_routes_refuse_read_only_callers(
    aggregator: _FakeAggregator, monkeypatch: pytest.MonkeyPatch
) -> None:
    read_only = _claims_client(monkeypatch, {"gateway:read"})
    for method, path in WRITE_ROUTES:
        refused = _write(read_only, method, path)
        assert refused.status_code == 403, (method, path)
        assert refused.json()["detail"] == "dashboard write capability required"
    # An API-key caller carries no capability set and passes the check; the
    # engine-backed work behind the hydrate routes is refused after it.
    for method, path in WRITE_ROUTES:
        passed = _write(read_only, method, path, **{"x-caller": "key"})
        assert passed.status_code != 403, (method, path)
    writer = _claims_client(monkeypatch, {"gateway:write"})
    for method, path in WRITE_ROUTES:
        assert _write(writer, method, path).status_code != 403, (method, path)


@pytest.mark.spec("ARBORA-OPS-R039.4")
def test_malformed_source_is_422_and_unknown_service_is_404(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    application = _ServedApplication()
    _GATEWAY.application_slot.set(application)
    engine_calls = application.calls
    refused = client.post("/api/dashboard/hydrate/bad%20source")
    assert refused.status_code == 422
    assert refused.json()["detail"] == "invalid hydration source"
    too_long = client.post("/api/dashboard/hydrate/" + "a" * 129)
    assert too_long.status_code == 422
    assert engine_calls == []
    assert client.get("/api/dashboard/data/bad..id/x").status_code == 404


@pytest.mark.spec("ARBORA-OPS-R039.5")
def test_daemon_status_key_sets_are_pinned(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _GATEWAY.application_slot.set(_App(None))
    idle = client.get("/api/dashboard/daemon/status").json()
    assert set(idle) == {"running", "role"}
    assert idle["running"] is False

    class Engine:
        def unified_daemon_status(self) -> dict[str, Any]:
            return {
                "running": True,
                "role": "primary",
                "threads": 3,
                "jobs": 2,
                "queue_depth": 0,
            }

    _GATEWAY.application_slot.set(_App(Engine()))
    busy = client.get("/api/dashboard/daemon/status").json()
    assert {"running", "role", "threads", "jobs", "queue_depth"} <= set(busy)


class _Directory:
    def __init__(self, outcome: Any, *, is_async: bool) -> None:
        self._outcome = outcome
        if is_async:

            async def shard_topology() -> dict[str, Any]:
                return self._answer()

        else:

            def shard_topology() -> dict[str, Any]:  # type: ignore[misc]
                return self._answer()

        self.shard_topology = shard_topology

    def _answer(self) -> dict[str, Any]:
        if isinstance(self._outcome, BaseException):
            raise self._outcome
        return dict(self._outcome)


class _App(_UnservedPort):
    def __init__(self, engine: Any) -> None:
        self._engine = engine

    async def execute_tool(self, tool: str, /, **kwargs: Any) -> Any:
        raise AssertionError("this fake serves no tools")

    async def invoke_operation(
        self,
        op_id: str,
        params: Mapping[str, Any],
        /,
        *,
        request: Any,
        idempotency_key: str | None = None,
        plan_ref: str | None = None,
    ) -> Any:
        raise AssertionError("this fake serves no operations")

    def engine(self) -> Any:
        if self._engine is None:
            raise RuntimeError("no engine installed")
        return self._engine


_SNAPSHOT = {
    "mode": "sharded",
    "cluster_id": "c1",
    "membership_epoch": 3,
    "placement_epoch": 7,
    "groups": 2,
    "endpoints": [
        {
            "endpoint": "a:1",
            "node_id": "1",
            "local": True,
            "reachable": True,
            "breaker": "closed",
        }
    ],
}


@pytest.mark.spec("ARBORA-OPS-R039.6")
@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync-wrapper"])
def test_daemon_shards_reads_engine_snapshot_and_refuses_when_absent(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, is_async: bool
) -> None:
    from medulla.placement import PlacementStaleError

    def install(engine: Any) -> None:
        _GATEWAY.application_slot.set(_App(engine))

    url = "/api/dashboard/daemon/shards"
    install(
        SimpleNamespace(placement_directory=_Directory(_SNAPSHOT, is_async=is_async))
    )
    answered = client.get(url)
    assert answered.status_code == 200
    assert answered.json() == _SNAPSHOT

    install(None)
    assert client.get(url).status_code == 503
    assert client.get(url).json()["detail"] == {"code": "UNAVAILABLE"}
    install(SimpleNamespace())
    assert client.get(url).status_code == 503
    install(
        SimpleNamespace(
            placement_directory=_Directory(
                PlacementStaleError("old"), is_async=is_async
            )
        )
    )
    stale = client.get(url)
    assert stale.status_code == 409
    assert stale.json()["detail"] == {"code": "PLACEMENT_STALE"}


@pytest.mark.spec("ARBORA-OPS-R039.9")
def test_capabilities_use_public_resolver_and_403_unchanged(
    client: TestClient,
) -> None:
    """The resolver is arbora's own; no meristem-internal module is imported."""
    import ast
    import inspect as _inspect

    tree = ast.parse(_inspect.getsource(dashboard_api))
    imported = {
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    } | {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert not {m for m in imported if m.split(".")[0] in {"meristem"}}

    request = SimpleNamespace(
        state=SimpleNamespace(user_claims={"sub": "u", "groups": []}),
        url=SimpleNamespace(path="/api/dashboard/full"),
    )
    with pytest.raises(dashboard_api.HTTPException) as refused:
        dashboard_api._require_dashboard_write(request)  # type: ignore[arg-type]
    assert refused.value.status_code == 403


@pytest.mark.spec("ARBORA-OPS-R039.7")
def test_hydration_routes_call_served_ingest_and_keep_refusal_codes(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    application = _ServedApplication()
    _GATEWAY.application_slot.set(application)
    one = client.post("/api/dashboard/hydrate/github")
    assert one.status_code == 200
    assert one.json() == {"job_id": "job-1", "source_id": "github"}
    op_id, params, key = application.calls[-1]
    assert (op_id, params["source_id"]) == ("ingest.sources.sync", "github")
    assert key and key.startswith("dashboard-hydrate-")
    every = client.post("/api/dashboard/hydrate")
    assert every.status_code == 200
    assert set(every.json()) == {"a/x", "b/y"}
    status = client.get("/api/dashboard/hydration-status")
    assert status.json() == {
        "a/x": {"configured": True, "last_job_id": "job-9"},
        "b/y": {"configured": True, "last_job_id": "job-9"},
    }
    _GATEWAY.application_slot.set(_ServedApplication(refuse="NOT_FOUND"))
    assert client.post("/api/dashboard/hydrate/github").status_code == 400
    _GATEWAY.application_slot.set(_ServedApplication(refuse="INTERNAL"))
    assert client.post("/api/dashboard/hydrate/github").status_code == 500
    _GATEWAY.application_slot.set(None)
    assert client.post("/api/dashboard/hydrate/github").status_code == 500
    assert client.post("/api/dashboard/hydrate/bad%20source").status_code == 422


class _HeldApplication(_ServedApplication):
    """Each sync waits for a confirmation until its own plan comes back."""

    async def invoke_operation(
        self, op_id: str, params: Mapping[str, Any], /, **kw: Any
    ) -> Any:
        from arbora.api.invoke.pipeline import OperationRefused

        plan = _plan_of(str(params.get("source_id")))
        if op_id == "ingest.sources.sync" and kw["plan_ref"] != plan:
            raise OperationRefused(
                "CONFIRMATION_REQUIRED",
                {"plan_ref": plan, "op": op_id, "effect": "write"},
            )
        return await super().invoke_operation(op_id, params, **_without_plan(kw))


def _plan_of(source: str) -> str:
    return f"arbora_plan:{hashlib.sha256(source.encode()).hexdigest()[:48]}"


def _without_plan(kw: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in kw.items() if name != "plan_ref"}


@pytest.mark.spec("ARBORA-OPS-R039.7")
def test_a_sync_that_waits_shows_its_plan_and_runs_with_it(client: TestClient) -> None:
    application = _HeldApplication()
    _GATEWAY.application_slot.set(application)
    held = client.post("/api/dashboard/hydrate/github")
    assert held.status_code == 428, held.text
    error = held.json()["error"]
    assert error["code"] == "CONFIRMATION_REQUIRED"
    assert error["details"]["plan_ref"] == _plan_of("github")
    assert "Arbora-Plan-Ref" in error["details"]["next_step"]
    assert application.calls == []

    every = client.post("/api/dashboard/hydrate").json()
    assert {
        source: answer["error"]["details"]["plan_ref"]
        for source, answer in every.items()
    } == {"a/x": _plan_of("a/x"), "b/y": _plan_of("b/y")}

    done = client.post(
        "/api/dashboard/hydrate/github",
        headers={"Arbora-Plan-Ref": _plan_of("github")},
    )
    assert done.status_code == 200
    assert done.json() == {"job_id": "job-1", "source_id": "github"}


@pytest.mark.spec("ARBORA-OPS-R039.5")
def test_nothing_is_started_from_the_page(client: TestClient) -> None:
    from arbora.core.environment import read_env

    before = read_env("KG_DAEMON_ROLE", "auto")
    answer = client.post("/api/dashboard/daemon/start")
    assert answer.status_code == 503
    assert answer.json()["detail"]["code"] == "UNAVAILABLE"
    assert "Nothing is started from here" in answer.json()["detail"]["message"]
    assert read_env("KG_DAEMON_ROLE", "auto") == before


class _CensusApplication(_ServedApplication):
    async def invoke_operation(
        self, op_id: str, params: Mapping[str, Any], /, **kw: Any
    ):
        if op_id == "fleet.catalog.list":
            self.calls.append((op_id, dict(params), None))
            return {
                "value": {"servers": [{"server": "uptime-kuma"}, {"server": "arr"}]}
            }
        if op_id == "ecosystem.widgets.read":
            self.calls.append((op_id, dict(params), None))
            return {
                "value": {
                    "rows": [{"key": "up", "label": "up", "value": 3}],
                    "source": params["widget"],
                    "degraded": False,
                    "fetched_at": "t",
                }
            }
        return await super().invoke_operation(op_id, params, **kw)


@pytest.mark.spec("ARBORA-OPS-R914")
def test_widget_list_and_data_come_from_served_operations(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """One path: the census lists widgets and ``ecosystem.widgets.read`` fills them."""
    from arbora.gateway.aggregator import Aggregator
    from arbora.gateway.config import ConfigManager
    from arbora.gateway.models import ServiceConfig, ServiceGroup

    application = _CensusApplication()
    _GATEWAY.application_slot.set(application)
    manager = ConfigManager(config_path=tmp_path / "services.yaml")
    manager.save(
        DashboardLayout(
            groups=[
                ServiceGroup(
                    name="g",
                    services=[
                        ServiceConfig(id="kuma", name="k", widget_type="uptime_kuma")
                    ],
                )
            ]
        )
    )
    _GATEWAY.aggregator.set(Aggregator(config_manager=manager))
    app = _app()
    dashboard_api.register_dashboard_routes(app)
    client = TestClient(app)

    listed = client.get("/api/dashboard/widgets").json()
    data = client.get("/api/dashboard/data/kuma").json()

    assert [item["widget_type"] for item in listed] == ["uptime_kuma", "arr"]
    assert data["fields"] == {"up": 3}
    assert (
        "ecosystem.widgets.read",
        {"widget": "uptime_kuma"},
        None,
    ) in application.calls
