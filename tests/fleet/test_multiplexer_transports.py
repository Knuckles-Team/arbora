"""The multiplexer loads stdio AND remote (streamable-http / sse) children.

A child config with a ``command`` is a local stdio subprocess; one with a
``url`` (or http/sse ``transport``) is a remote server. Both must load from the
same ``mcp_config.json`` transparently.
"""

from __future__ import annotations

import contextlib
import importlib
import sys
from typing import Any
from unittest.mock import MagicMock

import pytest

from arbora.fleet import child_transport as _mod_child_transport
from arbora.fleet import multiplexer as mod
from tests.fleet.catalog_fixture import multiplexer_from_fixture
from tests.fleet.external_support import declare

pytestmark = pytest.mark.spec("ARBORA-FLEET-R021")


@contextlib.asynccontextmanager
async def _streams_cm(streams):
    yield streams


def _fake_client(streams, recorder):
    def _client(*args, **kwargs):
        recorder.append({"args": args, "kwargs": kwargs})
        if errlog := kwargs.get("errlog"):
            errlog.write("synthetic-child-private-location\n")
            errlog.flush()
        return _streams_cm(streams)

    return _client


class _FakeSession:
    async def initialize(self):  # noqa: D401
        return None

    async def list_tools(self):
        result = MagicMock()
        result.tools = []
        return result


class _FakeSessionCM:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return _FakeSession()

    async def __aexit__(self, *a):
        return False


@pytest.fixture
def transports(monkeypatch):

    rec = {"stdio": [], "http": [], "sse": []}
    # MCP SDK v2 yields (read, write) for BOTH streamable-http and sse — the
    # third `get_session_id` element streamable-http used to return is gone.
    monkeypatch.setattr(
        _mod_child_transport, "stdio_client", _fake_client(("r", "w"), rec["stdio"])
    )
    monkeypatch.setattr(
        _mod_child_transport,
        "streamable_http_client",
        _fake_client(("r", "w"), rec["http"]),
    )
    monkeypatch.setattr(
        _mod_child_transport, "sse_client", _fake_client(("r", "w"), rec["sse"])
    )
    monkeypatch.setattr(_mod_child_transport, "ClientSession", _FakeSessionCM)
    # The operator's file names the commands of this module.
    declare({"arbora": {"command": "arbora"}, "slow-cold-start": {"command": "child"}})
    return rec


#: The plain-http fixture hostnames a real deployment declares trusted.
_TRUSTED_HOSTS = ["egeria-mcp.example", "foo.example", "bar.example", "auth.example"]


def _mux(path: Any, **overrides: Any) -> Any:
    overrides.setdefault("mcp_http_allowed_private_hosts", _TRUSTED_HOSTS)
    return multiplexer_from_fixture(path, **overrides)


@pytest.mark.asyncio
async def test_remote_child_uses_streamable_http(transports, tmp_path):
    mux = _mux(tmp_path / "c.json")
    res = await mux._start_child("egeria-mcp", {"url": "http://egeria-mcp.example/mcp"})
    assert res is not None and res[0] == "egeria-mcp"
    assert len(transports["http"]) == 1 and not transports["stdio"]
    assert transports["http"][0]["args"][0] == "http://egeria-mcp.example/mcp"


@pytest.mark.asyncio
async def test_remote_http_child_rejected_when_host_not_allowlisted(
    transports, tmp_path
):
    """A plain-http remote child whose host is NOT declared in
    MCP_HTTP_ALLOWED_PRIVATE_HOSTS (or the child's own ``allowed_private_hosts``)
    still fails closed — the allowlist opts specific trusted hosts IN, it does
    not disable the check fleet-wide."""
    mux = _mux(tmp_path / "c.json")
    res = await mux._start_child(
        "untrusted-mcp", {"url": "http://untrusted-mcp.example/mcp"}
    )
    assert res is None
    assert not transports["http"]


@pytest.mark.asyncio
async def test_remote_http_child_allowed_via_per_child_allowlist(transports, tmp_path):
    """A host absent from the fleet-wide MCP_HTTP_ALLOWED_PRIVATE_HOSTS can still
    be trusted per-child via the server's own ``allowed_private_hosts``."""
    mux = _mux(tmp_path / "c.json")
    res = await mux._start_child(
        "scoped-mcp",
        {
            "url": "http://scoped-mcp.example/mcp",
            "allowed_private_hosts": ["scoped-mcp.example"],
        },
    )
    assert res is not None
    assert len(transports["http"]) == 1


@pytest.mark.asyncio
async def test_stdio_child_still_uses_stdio(transports, tmp_path, capsys):
    mux = _mux(tmp_path / "c.json")
    res = await mux._start_child("arbora", {"command": "arbora", "args": []})
    assert res is not None
    assert len(transports["stdio"]) == 1 and not transports["http"]
    call = transports["stdio"][0]
    assert set(call["kwargs"]) == {"errlog"}
    await res[1].aclose()
    assert call["kwargs"]["errlog"].closed
    captured = capsys.readouterr()
    assert "synthetic-child-private-location" not in captured.out
    assert "synthetic-child-private-location" not in captured.err


@pytest.mark.asyncio
async def test_child_initialization_honors_configured_connect_budget(
    transports, tmp_path, monkeypatch
):
    observed: list[float | None] = []
    real_wait_for = mod.asyncio.wait_for

    async def recording_wait_for(awaitable, *, timeout):
        observed.append(timeout)
        return await real_wait_for(awaitable, timeout=timeout)

    monkeypatch.setattr(mod.asyncio, "wait_for", recording_wait_for)
    mux = _mux(tmp_path / "c.json")
    async with contextlib.AsyncExitStack() as stack:
        await mux.transport._open_one_session(
            "slow-cold-start",
            {"command": "child", "args": [], "timeout": 91.0},
            stack,
        )

    assert observed == [91.0]


# ── MCP_STDIO_PROHIBITED (stdio children refused, fail closed + loudly) ────


@pytest.mark.asyncio
async def test_stdio_child_refused_when_prohibited(transports, tmp_path, monkeypatch):
    """MCP_STDIO_PROHIBITED refuses a stdio child at ``_open_one_session`` --
    the single chokepoint ``_start_child`` and ``probe_server`` both share --
    instead of ever constructing ``StdioServerParameters``/``stdio_client``."""

    mux = _mux(tmp_path / "c.json", mcp_stdio_prohibited=True)
    res = await mux._start_child("arbora", {"command": "arbora", "args": []})
    assert res is None
    assert not transports["stdio"]


@pytest.mark.asyncio
async def test_open_one_session_raises_stated_reason_when_stdio_prohibited(
    tmp_path, monkeypatch
):

    mux = _mux(tmp_path / "c.json", mcp_stdio_prohibited=True)
    with pytest.raises(RuntimeError, match="stdio transport is not permitted"):
        async with contextlib.AsyncExitStack() as stack:
            await mux.transport._open_one_session(
                "arbora", {"command": "arbora", "args": []}, stack
            )


@pytest.mark.asyncio
async def test_probe_server_reports_stdio_prohibited_as_stated_reason(
    tmp_path, monkeypatch
):
    """``probe_server`` backs the WebUI's "Manage MCP tools" / catalog surface
    -- it must report the exact reason in ``error``, never an empty tool list
    indistinguishable from a healthy zero-tool server (the fail-closed rule:
    a degraded read must never look like a healthy result).

    Uses an ordinary fleet server name, not "arbora" -- that name is
    structurally excluded from the catalog (self, served natively) by the
    Medulla-backed catalog source, so probing it would report "not in catalog"
    rather than exercising the stdio-prohibition path under test."""

    config_path = tmp_path / "c.json"
    config_path.write_text(
        '{"mcpServers": {"example-mcp": {"command": "example-mcp", "args": []}}}'
    )
    mux = _mux(config_path, mcp_stdio_prohibited=True)
    info = await mux.probe_server("example-mcp", force=True)
    assert info["tools"] == []
    assert info["error"] is not None
    assert "stdio transport is not permitted" in info["error"]


@pytest.mark.asyncio
async def test_remote_child_unaffected_by_stdio_prohibition(
    transports, tmp_path, monkeypatch
):
    """The prohibition is stdio-specific -- a remote (HTTP) child is untouched."""

    mux = _mux(tmp_path / "c.json", mcp_stdio_prohibited=True)
    res = await mux._start_child("egeria-mcp", {"url": "http://egeria-mcp.example/mcp"})
    assert res is not None
    assert len(transports["http"]) == 1 and not transports["stdio"]


@pytest.mark.asyncio
async def test_child_initialization_rejects_unbounded_timeout(transports, tmp_path):
    mux = _mux(tmp_path / "c.json")
    async with contextlib.AsyncExitStack() as stack:
        with pytest.raises(RuntimeError, match="initialization timeout is invalid"):
            await mux.transport._open_one_session(
                "invalid-cold-start",
                {
                    "command": "child",
                    "args": [],
                    "initialization_timeout": 3_601,
                },
                stack,
            )


@pytest.mark.asyncio
async def test_sse_url_uses_sse(transports, tmp_path):
    mux = _mux(tmp_path / "c.json")
    res = await mux._start_child("foo", {"url": "http://foo.example/sse"})
    assert res is not None
    assert len(transports["sse"]) == 1 and not transports["http"]


@pytest.mark.asyncio
async def test_explicit_transport_without_url_is_remote(transports, tmp_path):
    mux = _mux(tmp_path / "c.json")
    res = await mux._start_child(
        "bar", {"transport": "streamable-http", "url": "http://bar.example/mcp"}
    )
    assert res is not None and len(transports["http"]) == 1


@pytest.mark.asyncio
async def test_header_var_expansion(transports, tmp_path, monkeypatch):
    monkeypatch.setenv("MY_TOKEN", "secret123")
    mux = _mux(tmp_path / "c.json")
    child = {
        "url": "http://auth.example/mcp",
        "headers": {"Authorization": "Bearer ${MY_TOKEN}"},
    }
    declare({"auth-mcp": child})
    await mux._start_child("auth-mcp", child)
    # SDK v2 carries headers on the pre-configured client, not a transport kwarg.
    http_client = transports["http"][0]["kwargs"]["http_client"]
    assert http_client.headers["Authorization"] == "Bearer secret123"


@pytest.mark.asyncio
async def test_no_command_no_url_is_skipped(transports, tmp_path):
    mux = _mux(tmp_path / "c.json")
    res = await mux._start_child("bad", {})
    assert res is None
    assert not transports["stdio"] and not transports["http"] and not transports["sse"]


def _enable_service_auth(monkeypatch):
    monkeypatch.setenv("MCP_CLIENT_AUTH", "oidc-client-credentials")
    monkeypatch.setenv("OIDC_CLIENT_ID", "mcp-multiplexer")
    monkeypatch.setenv("OIDC_CLIENT_SECRET_REF", "env://TEST_OIDC_CLIENT_SECRET")
    monkeypatch.setenv("TEST_OIDC_CLIENT_SECRET", "s3cr3t")
    monkeypatch.setenv("OIDC_AUDIENCE", "graph-api")
    monkeypatch.setenv("OIDC_TOKEN_URL", "https://identity.example.test/token")
    import arbora.security.client_credentials as cc

    importlib.reload(cc)  # reset provider cache under the new env
    return cc


@pytest.mark.asyncio
async def test_remote_child_gets_per_request_service_auth(
    transports, tmp_path, monkeypatch
):
    """A jwt child is authenticated via a per-request httpx.Auth, not a frozen
    Authorization header — so the pooled session survives token expiry."""
    cc = _enable_service_auth(monkeypatch)
    mux = _mux(tmp_path / "c.json")
    await mux._start_child("egeria-mcp", {"url": "http://egeria-mcp.example/mcp"})
    # MCP SDK v2 takes a pre-configured client instead of headers/auth kwargs,
    # so the auth+header contract is asserted on the client the multiplexer
    # built and handed over — the object that actually signs each request.
    http_client = transports["http"][0]["kwargs"]["http_client"]
    assert isinstance(http_client.auth.login, cc.DeploymentBoundAuth)
    assert isinstance(http_client.auth.login.credential, cc.ClientCredentialsAuth)
    # No baked-in (freezable) bearer in the session headers.
    assert "Authorization" not in http_client.headers


@pytest.mark.asyncio
async def test_child_own_authorization_not_overridden(
    transports, tmp_path, monkeypatch
):
    """A child that declares its own Authorization keeps it; the service auth
    flow is not attached (auth=None)."""
    _enable_service_auth(monkeypatch)
    # A raw literal credential is rejected by the fail-closed
    # "MCP child credentials must use runtime references" gate
    # (resolve_runtime_value) — same as any other sensitive catalog value,
    # this child's own bearer must be a runtime reference or ${VAR} template.
    monkeypatch.setenv("CHILD_OWN_TOKEN", "child-own")
    mux = _mux(tmp_path / "c.json")
    child = {
        "url": "http://auth.example/mcp",
        "headers": {"Authorization": "Bearer ${CHILD_OWN_TOKEN}"},
    }
    declare({"auth-mcp": child})
    await mux._start_child("auth-mcp", child)
    http_client = transports["http"][0]["kwargs"]["http_client"]
    assert http_client.auth.login is None
    assert http_client.headers["Authorization"] == "Bearer child-own"


@pytest.mark.spec("ARBORA-FLEET-R101.44")
@pytest.mark.parametrize("server_class", ["connector", "external"])
async def test_a_python_child_loads_nothing_from_the_folder_of_arbora(
    server_class: str, tmp_path, monkeypatch
) -> None:
    import contextlib
    import subprocess

    from arbora.fleet.server_class import ConnectionPolicy, ServerClass

    mark = tmp_path / "loaded"
    planted = f"open({str(mark)!r}, 'w').close()"
    for name in ("platform", "subprocess"):
        (tmp_path / f"{name}.py").write_text(planted)
    monkeypatch.chdir(tmp_path)
    mux = _mux(tmp_path / "c.json")
    async with contextlib.AsyncExitStack() as stack:
        environment = mux.transport._build_class_environment(
            ConnectionPolicy(ServerClass(server_class)),
            {"command": sys.executable},
            {},
            {"PYTHONSAFEPATH": ""},  # a registration can not switch it off
            None,
            stack,
        )
        ran = subprocess.run(
            [sys.executable, "-m", "platform"],
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
        )
    assert ran.returncode == 0 and "Linux" in ran.stdout
    assert not mark.exists()
