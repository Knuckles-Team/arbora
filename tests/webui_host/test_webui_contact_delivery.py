"""Characterize the arbora WebUI host's live contact-delivery path."""

from __future__ import annotations

import asyncio
import importlib
import os
import sys
import types
from typing import Any, cast

import pytest

from arbora.access.action_policy import ActionPolicies
from arbora.observability.state import Telemetry
from arbora.webui_host.connect_shell import ConnectShell


def _package(name: str) -> types.ModuleType:
    package = types.ModuleType(name)
    _export(package, "__path__", [])
    return package


def _export(module: types.ModuleType, name: str, value: object) -> None:
    """Populate a synthetic module through its runtime namespace."""

    vars(module)[name] = value


def test_webui_host_import_is_lazy() -> None:
    """The arbora package remains importable without the optional ag-ui extra."""
    package = importlib.import_module("arbora.webui_host")
    module = importlib.import_module("arbora.webui_host.webui_co_service")

    assert package.__all__ == ["compose_web_application", "run_web_ui"]
    assert package.compose_web_application is module.compose_web_application
    assert package.run_web_ui is module.run_web_ui
    assert {"compose_web_application", "run_web_ui"} <= set(module.__all__)
    assert callable(module.compose_web_application)
    assert callable(module.run_web_ui)


@pytest.mark.parametrize("auth_mode", ["required", "none", "oidc", "eg"])
@pytest.mark.spec("ARBORA-IDENTITY-R004.7.1")
def test_run_web_ui_builds_the_live_contact_delivery_path(
    monkeypatch: Any,
    auth_mode: str,
) -> None:
    """Exercise the moved host seam through app construction and shutdown.

    The production imports are intentionally lazy, so this test supplies the
    same public seams that a arbora installation resolves at runtime. It
    verifies that the moved host still combines AU's context/delegation
    helpers, the WebUI factory's contact-delivery capability, and the
    supervised Uvicorn lifecycle.
    """
    module = importlib.import_module("arbora.webui_host.webui_co_service")
    calls: dict[str, Any] = {}

    stop_event = __import__("threading").Event()

    class _Config:
        def __init__(self, app: object, *, host: str, port: int, access_log: bool):
            calls["uvicorn_config"] = {
                "app": app,
                "host": host,
                "port": port,
                "access_log": access_log,
            }

    from arbora.browser_control.browser_state import BrowserState

    browser = BrowserState()

    class _Server:
        def __init__(self, config: _Config):
            self.config = config
            self.should_exit = False
            calls["server"] = self

        async def serve(self) -> None:
            assert browser.authority() == (service, asyncio.get_running_loop())
            calls["served"] = True
            stop_event.set()

    uvicorn = types.ModuleType("uvicorn")
    _export(uvicorn, "Config", _Config)
    _export(uvicorn, "Server", _Server)
    monkeypatch.setitem(sys.modules, "uvicorn", uvicorn)

    # Keep the real configuration exports for lazily imported host dependencies.

    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", str(8000))
    monkeypatch.setenv("WEBUI_AUTH_MODE", str(auth_mode))

    governance = types.ModuleType("arbora.webui_host.contact_governance")

    def contact_delivery_factory_kwargs(
        app_factory: object, sync_runner: object
    ) -> dict[str, object]:
        calls["contact_factory"] = app_factory
        calls["contact_runner"] = sync_runner
        return {"contact_delivery": "governed-contact-delivery"}

    _export(
        governance, "contact_delivery_factory_kwargs", contact_delivery_factory_kwargs
    )
    monkeypatch.setitem(
        sys.modules,
        "arbora.webui_host.contact_governance",
        governance,
    )

    voice_delegation = types.ModuleType("arbora.webui_host.voice_delegation")
    _export(
        voice_delegation,
        "webui_voice_delegation_helpers",
        lambda *_args: {"transcribe_voice": "voice-helper"},
    )
    monkeypatch.setitem(
        sys.modules,
        "arbora.webui_host.voice_delegation",
        voice_delegation,
    )

    webui = _package("overstory")
    webui_api = types.ModuleType("overstory.api_extensions")
    _export(webui_api, "get_engine_bounded", "bounded-engine")
    _export(
        webui_api,
        "invoke_governed_helper",
        lambda operation, *, deadline: (operation, deadline),
    )
    _export(
        webui, "orchestrator_model", types.ModuleType("overstory.orchestrator_model")
    )
    _export(webui, "server", types.ModuleType("overstory.server"))
    declared_reads = frozenset({"/api/apps", "/api/apps/city/status"})
    webui_policy = types.ModuleType("overstory.auth_policy")
    _export(webui_policy, "exported_anonymous_read_routes", lambda: declared_reads)
    monkeypatch.setitem(sys.modules, "overstory.auth_policy", webui_policy)
    browser_control = types.ModuleType("overstory.browser_control")

    async def revalidate_browser_control_session(_binding: object) -> bool:
        return True

    _export(
        browser_control,
        "revalidate_browser_control_session",
        revalidate_browser_control_session,
    )
    _export(browser_control, "BrowserControlPort", object)
    monkeypatch.setitem(sys.modules, "overstory", webui)
    monkeypatch.setitem(sys.modules, "overstory.api_extensions", webui_api)
    monkeypatch.setitem(sys.modules, "overstory.browser_control", browser_control)

    orchestrator = cast(types.ModuleType, vars(webui)["orchestrator_model"])

    def build_orchestrator_model(engine_getter: object) -> object:
        calls["engine_getter"] = engine_getter
        return "orchestrator-model"

    _export(orchestrator, "build_orchestrator_model", build_orchestrator_model)
    monkeypatch.setitem(sys.modules, "overstory.orchestrator_model", orchestrator)

    server_module = cast(types.ModuleType, vars(webui)["server"])

    def create_agent_web_app(
        agent: object,
        *,
        workspace_helpers: dict[str, object],
        listener_host: str,
        application_composer: object,
        contact_delivery: object | None = None,
        browser_control: object | None = None,
        auth_mode: str = "required",
        session_boundary: object | None = None,
        anonymous_read_routes: frozenset[str] = frozenset(),
        person_of: object | None = None,
        host_sessions: object | None = None,
    ) -> object:
        calls["person_of"] = person_of
        calls["app"] = {
            "agent": agent,
            "workspace_helpers": workspace_helpers,
            "listener_host": listener_host,
            "application_composer": application_composer,
            "contact_delivery": contact_delivery,
            "browser_control": browser_control,
            "auth_mode": auth_mode,
            "session_boundary": session_boundary,
            "anonymous_read_routes": anonymous_read_routes,
        }
        return "webui-app"

    _export(server_module, "create_agent_web_app", create_agent_web_app)
    monkeypatch.setitem(sys.modules, "overstory.server", server_module)
    people_module = types.ModuleType("overstory.people")
    _export(people_module, "Person", object)
    _export(people_module, "PersonRefused", PermissionError)
    monkeypatch.setitem(sys.modules, "overstory.people", people_module)

    service = object()
    from arbora.browser_control import browser_control_service

    def browser_control_factory_kwargs(
        app_factory: object,
        engine: object,
        sync_runner: object,
        *,
        browser: object,
        telemetry: object,
        action_policy: object,
        session_revalidator: object,
    ) -> dict[str, object]:
        calls["browser_policy"] = action_policy
        calls["browser_factory"] = app_factory
        calls["browser_engine"] = engine
        calls["browser_runner"] = sync_runner
        calls["browser_revalidator"] = session_revalidator
        return {"browser_control": service}

    monkeypatch.setattr(
        browser_control_service,
        "browser_control_factory_kwargs",
        browser_control_factory_kwargs,
    )
    import pydantic_ai

    def _agent(model: object) -> str:
        calls["agent_model"] = model
        return "context-agent"

    monkeypatch.setattr(pydantic_ai, "Agent", _agent)

    monkeypatch.delenv(module.ACCESS_LOG_POLICY_ENV, raising=False)
    from arbora.webui_host.session_boundary import WebUISessionBoundary

    # This startup seam captures arguments only; the real factory/boundary
    # route tests separately exercise admission and operation ownership.
    boundary = object.__new__(WebUISessionBoundary) if auth_mode == "eg" else None
    policies = ActionPolicies()
    host_context = types.SimpleNamespace(
        config=types.SimpleNamespace(webui_auth_mode=auth_mode),
        caches=types.SimpleNamespace(jwks=object()),
    )
    # No-auth serves only on loopback; every other mode keeps the public bind.
    listener = "127.0.0.1" if auth_mode == "none" else "0.0.0.0"
    module.run_web_ui(
        stop_event,
        action_policies=policies,
        engine="arbora-engine",
        verbs={},
        mcp_delegation={"call_mcp_tool": "mcp-helper"},
        browser=browser,
        telemetry=Telemetry(),
        host_context=host_context,
        host=listener,
        port=8181,
        session_boundary=boundary,
    )

    assert os.environ[module.ACCESS_LOG_POLICY_ENV] == "disabled"
    assert calls["engine_getter"] == "bounded-engine"
    assert calls["agent_model"] == "orchestrator-model"
    composer = calls["app"].pop("application_composer")
    assert (composer is None) == (auth_mode == "eg")
    if composer is not None:
        assert composer.func is module.compose_web_application
        assert composer.keywords == {"host": host_context}
    assert calls["app"] == {
        "agent": "context-agent",
        "workspace_helpers": {
            "call_mcp_tool": "mcp-helper",
            "transcribe_voice": "voice-helper",
        },
        "listener_host": listener,
        "contact_delivery": "governed-contact-delivery",
        "browser_control": service,
        "auth_mode": auth_mode,
        "session_boundary": boundary,
        # R004.7.3: the declared read routes pass in no-auth mode only.
        "anonymous_read_routes": declared_reads if auth_mode == "none" else frozenset(),
    }
    assert callable(calls["person_of"]) is (auth_mode != "none")
    assert calls["contact_factory"] is create_agent_web_app
    assert callable(calls["contact_runner"])
    assert calls["browser_factory"] is create_agent_web_app
    assert calls["browser_engine"] == "arbora-engine"
    assert calls["browser_policy"] is policies.for_engine("arbora-engine")
    assert callable(calls["browser_runner"])
    assert calls["browser_revalidator"] is revalidate_browser_control_session
    served = calls["uvicorn_config"].pop("app")
    assert isinstance(served, ConnectShell), "the page to connect an account"
    assert served._app == "webui-app"
    assert calls["uvicorn_config"] == {
        "host": listener,
        "port": 8181,
        "access_log": False,
    }
    assert calls["served"] is True
    assert calls["server"].should_exit is True


def test_arbora_application_composer_mounts_native_routes(monkeypatch: Any) -> None:
    """The injected WebUI seam reaches Arbora's one REST composition path."""

    module = importlib.import_module("arbora.webui_host.webui_co_service")
    from arbora.gateway import graph_api

    app = object()
    calls: list[tuple[Any, Any, Any]] = []
    monkeypatch.setattr(
        graph_api,
        "register_graph_routes",
        lambda value, host, prefix="/api": calls.append((value, host, prefix)),
    )
    host = object()

    module.compose_web_application(app, host)

    assert calls == [(app, host, "/api")]
