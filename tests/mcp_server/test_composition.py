"""Live wiring and contract tests for the native MCP composition."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastmcp import FastMCP

from arbora.access.action_policy import ActionPolicies
from arbora.browser_control.browser_state import BrowserState
from arbora.core.settings import RuntimeConfig
from arbora.fleet.oauth_brokers import RemoteOAuthBrokers
from arbora.fleet.state import FleetState
from arbora.gateway.state import GatewayState
from arbora.mcp_server import runtime
from arbora.mcp_server.composition import (
    NativeGatewayApplication,
    install_gateway_application,
    start_composed_services,
)
from arbora.mcp_server.content_start import ContentStart, ContentState
from arbora.mcp_server.host_caches import ToolTable, build_host_caches
from arbora.mcp_server.server import _register_semantic_content
from arbora.mcp_server.webui_mcp_delegation import webui_mcp_delegation_helpers
from arbora.observability.state import Telemetry, build_health_state
from arbora.security.process_authority import ProcessAuthority


def test_native_action_route_contract_serves_only_registered_tools() -> None:
    caches = build_host_caches(RuntimeConfig())
    runtime.ensure_tools_registered(caches)
    assert set(caches.tools.routes) == set(caches.tools)
    assert caches.tools.routes["browser_control"] == "/browser/control"
    assert caches.tools.routes["graph_a2a"] == "/graph/a2a"


def test_bootstrap_holds_no_injected_runtime_state() -> None:
    """No process authority state lives on a module, and nothing is injected."""
    from arbora.mcp_server import bootstrap

    for name in (
        "_AGENT_ID",
        "_SESSION_ID",
        "_PROCESS_AUTHORITY_STOP",
        "_PROCESS_AUTHORITY_THREAD",
        "_PROCESS_SESSION_REFRESH_LOCK",
        "_process_session",
        "set_process_session",
    ):
        assert not hasattr(bootstrap, name), name
    for name in (
        "_PROCESS_SESSION",
        "_PROCESS_SESSION_REFRESH_LOCK",
        "_PROCESS_AUTHORITY_STOP",
        "_PROCESS_AUTHORITY_THREAD",
        "set_process_session",
    ):
        assert not hasattr(runtime, name), name


@pytest.mark.asyncio
async def test_installed_gateway_port_dispatches_native_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def execute(_tools: Any, tool: str, **kwargs: Any) -> dict[str, Any]:
        calls.append((tool, kwargs))
        return {"ok": True}

    monkeypatch.setattr(runtime, "_execute_tool", execute)
    gateway = GatewayState()
    application = install_gateway_application(
        gateway=gateway,
        fleet=FleetState(),
        engine_provider=lambda: None,
        caches=build_host_caches(RuntimeConfig()),
    )

    assert gateway.application() is application
    assert await gateway.application().execute_tool("graph_query", query="MATCH") == {
        "ok": True
    }
    assert calls == [("graph_query", {"query": "MATCH"})]


@pytest.mark.spec("ARBORA-HOST-R007.2.68")
def test_webui_co_service_uses_arbora_host(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[tuple[str, Any]] = []

    class Supervisor:
        def start_service(self, name: str, runner: Any, session: Any) -> None:
            started.append((name, runner))

    monkeypatch.setattr(
        "arbora.mcp_server.composition.detect_composition",
        lambda engine, **kwargs: SimpleNamespace(
            messaging_intake_configured=False,
            messaging_configured=False,
            web_ui_enabled=True,
        ),
    )
    monkeypatch.setattr("arbora.mcp_server.composition.CoServiceSupervisor", Supervisor)

    policies = ActionPolicies()
    engine = object()
    tools = ToolTable(ProcessAuthority(config=RuntimeConfig()))
    browser = BrowserState()
    telemetry = Telemetry()
    host = object()
    start_composed_services(
        object(),
        engine,
        action_policies=policies,
        tools=tools,
        browser=browser,
        telemetry=telemetry,
        host=host,
        settings=RuntimeConfig(),
    )

    assert started[0][0] == "overstory"
    assert started[0][1].func.__module__ == "arbora.webui_host.webui_co_service"
    keywords = dict(started[0][1].keywords)
    delegation = keywords.pop("mcp_delegation")
    assert keywords == {
        "action_policies": policies,
        "engine": engine,
        "verbs": tools.verbs,
        "browser": browser,
        "telemetry": telemetry,
        "host_context": host,
    }
    assert set(delegation) == set(webui_mcp_delegation_helpers(tools))


# spec: ARBORA-HOST-R011
def test_messaging_co_service_reaches_arbora_owned_intake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Arbora, not the agent runtime, admits configured channels to the host.

    Proves requirement ARBORA-HOST-R011's host wiring: ``start_composed_services``
    reaches ``arbora.messaging.intake.start_messaging_intake`` for the
    "messaging" co-service rather than the agent runtime's own daemon.
    """
    calls: list[tuple[Any, Any, tuple[str, ...]]] = []

    def fake_start(supervisor: Any, engine: Any, session: Any, platforms: Any) -> None:
        calls.append((engine, session, tuple(platforms)))

    monkeypatch.setattr(
        "arbora.mcp_server.composition.detect_composition",
        lambda engine, **kwargs: SimpleNamespace(
            messaging_intake_configured=True,
            messaging_configured=True,
            messaging_platforms=("telegram",),
            intake_platforms=("telegram",),
            web_ui_enabled=False,
        ),
    )
    monkeypatch.setattr(
        "arbora.mcp_server.composition.start_messaging_intake", fake_start
    )

    engine = object()
    session = object()
    start_composed_services(
        session,
        engine,
        action_policies=ActionPolicies(),
        tools=ToolTable(ProcessAuthority(config=RuntimeConfig())),
        browser=BrowserState(),
        telemetry=Telemetry(),
        host=object(),
        settings=RuntimeConfig(),
    )

    assert calls == [(engine, session, ("telegram",))]


def test_messaging_intake_requires_gateway_daemon_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Single Telegram/messaging owner.

    The main server (``KG_DAEMON_ROLE=client``, the default for every
    entry point other than ``arbora.gateway.daemon``) must never start
    inbound polling — even with ``MESSAGING_INTAKE_ENABLED=true`` and a
    configured ``TELEGRAM_BOT_TOKEN`` — because a present token alone must
    not decide pollership (the ``getUpdates`` 409 conflict-loop root
    cause). Only the gateway daemon process (``KG_DAEMON_ROLE=host``) may
    own intake.

    Spec: none (fix-forward)
    """
    from arbora.mcp_server import composition

    monkeypatch.setattr(
        composition, "configured_platforms", lambda engine: ("telegram",)
    )

    monkeypatch.setenv("MESSAGING_INTAKE_PLATFORMS", "telegram")
    monkeypatch.setenv("KG_DAEMON_ROLE", "client")
    client_plan = composition.detect_composition(
        None, settings=RuntimeConfig(), messaging_intake_enabled=True
    )
    assert client_plan.messaging_configured is True
    assert client_plan.messaging_intake_configured is False

    monkeypatch.setenv("KG_DAEMON_ROLE", "host")
    daemon_plan = composition.detect_composition(
        None, settings=RuntimeConfig(), messaging_intake_enabled=True
    )
    assert daemon_plan.messaging_intake_configured is True


def test_gateway_adapter_satisfies_runtime_protocol() -> None:
    from arbora.gateway.ports import GatewayApplicationPort

    assert isinstance(
        NativeGatewayApplication(
            fleet=FleetState(),
            engine_provider=lambda: None,
            caches=build_host_caches(RuntimeConfig()),
        ),
        GatewayApplicationPort,
    )


def test_gateway_adapter_uses_native_oauth_binding_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = object()
    expected = (object(),)
    monkeypatch.setattr(
        RemoteOAuthBrokers,
        "grant_bindings",
        lambda _brokers, value: expected if value is actor else (),
    )

    application = NativeGatewayApplication(
        fleet=FleetState(),
        engine_provider=lambda: None,
        caches=build_host_caches(RuntimeConfig()),
    )
    assert application.remote_oauth_grant_bindings(actor) is expected


def test_console_script_targets_native_serving_entrypoint() -> None:
    pyproject = Path(__file__).parents[2] / "pyproject.toml"
    assert 'arbora = "arbora.console:main"' in pyproject.read_text()


def test_arbora_runtime_shapes_use_connector_content_contract() -> None:
    """Arbora serves its shapes and packaged skills as SDK connector content.

    The public ``arbora-development``, ``arbora-deployment`` and
    ``arbora-genesis`` skills ship under ``arbora/skills`` (package data
    found by the SDK directory convention), so the SDK
    registers exactly one skills-directory provider rooted there and nothing
    else: 49 prompts, the runtime shapes resource and the state-machine ontology
    (ARBORA-IDENTITY-R027.6), which also makes the SDK serve the live
    ``connector://resources`` declaration.
    """
    import anyio
    from fastmcp.skills.provider import SkillsDirectoryProvider
    from scion_sdk.mcp.content import (
        ConnectorContent,
        register_connector_content,
    )

    import arbora.skills
    from arbora.core.providers import own_content

    class Mcp:
        name = "arbora"

        def __init__(self) -> None:
            self.resources: list[Any] = []
            self.providers: list[Any] = []

        def add_resource(self, resource: Any) -> None:
            self.resources.append(resource)

        def add_provider(self, provider: Any) -> None:
            self.providers.append(provider)

        def add_prompt(self, prompt: Any) -> None:
            raise AssertionError("Arbora does not package an SDK prompt")

    class Mcp2(Mcp):
        name = "arbora"

        def add_prompt(self, prompt: Any) -> None:
            self.prompts = [*getattr(self, "prompts", []), prompt]

        def resource(self, uri: str, **_meta: Any) -> Any:
            # The SDK serves the live ``connector://resources`` declaration of
            # a package that ships ontology files.
            def register(function: Any) -> Any:
                self.live = [*getattr(self, "live", []), uri]
                return function

            return register

    mcp = Mcp2()
    own = own_content()
    registration = register_connector_content(
        mcp,
        ConnectorContent(
            connector=own.name, package_root=own.dirs.root, package_version=own.version
        ),
    )

    assert (registration.skills, registration.prompts, registration.resources) == (
        17,
        51,
        2,
    )
    assert sorted(str(r.uri) for r in mcp.resources) == [
        "connector://release",
        f"ontology://{own.name}/state_machines.ttl",
        f"seed://{own.name}/identity.ttl",
        f"shapes://{own.name}/runtime.shapes.ttl",
    ]
    assert mcp.live == ["connector://resources"]
    # The skills directory, plus the SDK data-resource provider that every
    # package shipping ontology files gets.
    skill_providers = [p for p in mcp.providers if type(p) is SkillsDirectoryProvider]
    assert len(skill_providers) == 1
    assert [type(provider).__name__ for provider in mcp.providers[1:]] == [
        "_DataResourceProvider",
        "_DerivedOntologyProvider",
    ]
    (provider,) = skill_providers
    skills_root = Path(arbora.skills.__file__).resolve().parent
    assert sorted(path.parent.name for path in skills_root.glob("*/SKILL.md")) == [
        "agent-builder",
        "arbora-deployment",
        "arbora-development",
        "arbora-evolution",
        "arbora-genesis",
        "arbora-repository-development",
        "autonomous-contribution",
        "graph-engine-and-modalities",
        "graph-ingestion-and-integration",
        "graph-modeling-and-mutation",
        "graph-orchestration-and-automation",
        "graph-query-and-explanation",
        "graph-research-and-analysis",
        "graph-runtime-and-governance",
        "meristem-source-integration",
        "using-arbora",
        "working-in-a-run",
    ]
    skill_uris = sorted(
        str(resource.uri) for resource in anyio.run(provider.list_resources)
    )
    # Every skill serves its entry file, its manifest and each supporting file
    # of its directory, one resource per file.
    supporting = sorted(
        f"skill://{path.relative_to(skills_root).as_posix()}"
        for path in skills_root.glob("*/**/*")
        if path.is_file()
        and path.name != "SKILL.md"
        and "__pycache__" not in path.parts
        and path.suffix not in {".py", ".pyc"}
    )
    assert skill_uris == sorted(
        [
            "skill://agent-builder/SKILL.md",
            "skill://agent-builder/_manifest",
            "skill://arbora-deployment/SKILL.md",
            "skill://arbora-deployment/_manifest",
            "skill://arbora-development/SKILL.md",
            "skill://arbora-development/_manifest",
            "skill://arbora-evolution/SKILL.md",
            "skill://arbora-evolution/_manifest",
            "skill://arbora-genesis/SKILL.md",
            "skill://arbora-genesis/_manifest",
            "skill://arbora-repository-development/SKILL.md",
            "skill://arbora-repository-development/_manifest",
            "skill://autonomous-contribution/SKILL.md",
            "skill://autonomous-contribution/_manifest",
            "skill://graph-engine-and-modalities/SKILL.md",
            "skill://graph-engine-and-modalities/_manifest",
            "skill://graph-ingestion-and-integration/SKILL.md",
            "skill://graph-ingestion-and-integration/_manifest",
            "skill://graph-modeling-and-mutation/SKILL.md",
            "skill://graph-modeling-and-mutation/_manifest",
            "skill://graph-orchestration-and-automation/SKILL.md",
            "skill://graph-orchestration-and-automation/_manifest",
            "skill://graph-query-and-explanation/SKILL.md",
            "skill://graph-query-and-explanation/_manifest",
            "skill://graph-research-and-analysis/SKILL.md",
            "skill://graph-research-and-analysis/_manifest",
            "skill://graph-runtime-and-governance/SKILL.md",
            "skill://graph-runtime-and-governance/_manifest",
            "skill://meristem-source-integration/SKILL.md",
            "skill://meristem-source-integration/_manifest",
            "skill://using-arbora/SKILL.md",
            "skill://using-arbora/_manifest",
            "skill://working-in-a-run/SKILL.md",
            "skill://working-in-a-run/_manifest",
            *supporting,
        ]
    )

    (resource,) = [r for r in mcp.resources if str(r.uri).startswith("shapes://")]
    body = Path(resource.path).read_bytes()
    assert str(resource.uri) == "shapes://arbora/runtime.shapes.ttl"
    assert resource.name == "shapes://arbora/runtime.shapes.ttl"
    assert resource.mime_type == "text/turtle"
    assert len(body) == 2819
    assert hashlib.sha256(body).hexdigest() == (
        "bdd5a65807aa8ea1d57c59044de08b332d3c88df674a5b543b513f6a85de4fe8"
    )


def _load(content: ContentStart) -> None:
    content.begin()
    while content.state is ContentState.LOADING:
        time.sleep(0.01)


def test_public_mcp_serves_every_declared_provider_without_relabelling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    arbora = object()
    au = object()
    calls: list[tuple[object, object]] = []
    mcp = FastMCP("t")
    probes = build_health_state().probes
    monkeypatch.setattr(
        "arbora.mcp_server.server.default_content_providers",
        lambda: (lambda: arbora, lambda: au),
    )
    monkeypatch.setattr(
        "arbora.mcp_server.server.register_installed_content",
        lambda target, providers: calls.append((target, providers)),
    )

    content = _register_semantic_content(mcp, probes)

    assert calls == []  # it loads once arbora serves (ARBORA-HOST-R051.2)
    _load(content)
    assert len(calls) == 1
    assert probes.get("installed_content") == content.probe
    assert [provider() for provider in cast(Any, calls[0][1])] == [arbora, au]


@pytest.mark.spec("ARBORA-DEPLOY-R018.9")
def test_the_anonymous_engine_env_binds_every_required_connector_to_the_no_auth_principal() -> (
    None
):
    """The no-auth engine binds connector-pack import to the no-auth
    principal (ARBORA-DEPLOY-R018.9), and the provisioned connector set is
    runtime-determined — one connector per installed content-declaring
    package. Every connector the deployment requires at startup must
    resolve to the no-auth principal under the engine's own lookup rule (an
    exact name wins, a ``*`` entry is the fallback); a binding that names
    one connector leaves every other pack import refused with
    IMPORTER_MISMATCH.
    """
    from arbora.mcp_server.composition import _anonymous_importer_env
    from arbora.security.anonymous import PRINCIPAL
    from arbora.semantic_content import required_content_connectors

    configured = _anonymous_importer_env()["MEDULLA_CONNECTOR_PACK_IMPORTERS"]
    no_auth_importer = PRINCIPAL

    def bootstrap_importer(connector: str) -> str | None:
        # The engine's lookup rule, in the form its bootstrap reads it.
        fallback: str | None = None
        for entry in configured.split(","):
            name, _, principal = entry.partition("=")
            if name == connector:
                return principal
            if name == "*":
                fallback = principal
        return fallback

    required = required_content_connectors()
    assert required, "the deployment declares no content connector to bind"
    for connector in required:
        assert bootstrap_importer(connector) == no_auth_importer, (
            f"the no-auth engine env leaves {connector!r} unbound; its pack "
            "import would be refused IMPORTER_MISMATCH"
        )
