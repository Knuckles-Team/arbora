"""The rendered sandbox runs Arbora and the web UI in no-auth mode on loopback (R019.1)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from arbora.deployment import sandbox
from arbora.identity.sandbox_principal import SandboxPrincipalRefusal
from tests.deployment.sandbox_stack import city_seams


@pytest.mark.spec("ARBORA-DEPLOY-R019.1")
def test_render_sets_both_no_auth_modes_and_the_web_ui_co_service() -> None:
    rendered = sandbox.render_sandbox(engine_port=19100, webui_port=18080)

    env = rendered["environment"]
    assert env["ARBORA_AUTH_MODE"] == sandbox.NO_AUTH_MODE == "none"
    assert env["WEBUI_AUTH_MODE"] == "none"
    assert env["ENABLE_WEB_UI"] == "true"
    assert env["ARBORA_WEBUI_PORT"] == "18080"
    assert rendered["co_services"] == ["webui"]
    assert all(
        address.startswith("127.0.0.1:") for address in rendered["listeners"].values()
    )


@pytest.mark.spec("ARBORA-DEPLOY-R019.1")
@pytest.mark.parametrize("host", ["0.0.0.0", "10.0.0.5", "localhost", "::"])
def test_render_refuses_anything_but_loopback(host: str) -> None:
    with pytest.raises(SandboxPrincipalRefusal) as refused:
        sandbox.render_sandbox(engine_port=19100, bind_host=host)
    assert refused.value.code == "SANDBOX_PRINCIPAL_NOT_LOOPBACK"


@pytest.mark.spec("ARBORA-DEPLOY-R019.5")
def test_up_builds_the_child_environment_without_ambient_auth_or_user_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A shell with token, issuer, TLS or engine settings must not reach the child."""
    import argparse
    import json
    import sys
    import time

    ambient = {
        "TOKEN_ISSUER": "https://idp.example.test",
        "OIDC_CLIENT_SECRET": "ambient-secret",
        "ARBORA_TOKEN_JWKS_URI": "https://idp.example.test/jwks",
        "ENGINE_TLS_CERT": "/etc/ssl/ambient.pem",
        "ARBORA_CONFIG_DIR": "/srv/operator/config/arbora",
        "KEEP_ME": "kept",
    }
    for name, value in ambient.items():
        monkeypatch.setenv(name, value)

    class Engine:
        def ensure(self, port: int, persist_dir: Path, extra: Any) -> Any:
            return type("Endpoint", (), {"address": f"127.0.0.1:{port}"})()

        def stand_down(self, address: str) -> None: ...

    seen: list[dict[str, str]] = []
    monkeypatch.setattr(sandbox, "resolve_engine", lambda *a, **k: "pinned")
    args = argparse.Namespace(
        root=str(tmp_path),
        principal="operator",
        second_tenant_principal=None,
        port=19400,
        serving_port=19401,
        webui_port=19402,
    )

    def record(command: Any, environment: Any) -> int:
        seen.append(dict(environment))
        return 1

    sandbox.up(args, Engine(), hold=False, seams=city_seams(record))
    environment = seen[0]
    for name in ambient:
        if name != "KEEP_ME" and name != "ARBORA_CONFIG_DIR":
            assert name not in environment, name
    assert environment["KEEP_ME"] == "kept"
    assert environment["ARBORA_AUTH_MODE"] == "none"
    config = Path(environment["ARBORA_CONFIG_DIR"])
    assert config == tmp_path / sandbox.CONFIG_DIR and config.is_dir()
    assert list(config.iterdir()) == []

    # The launcher adds nothing ambient back: a real child sees the clean environment.
    probe = tmp_path / "probe.json"
    sandbox._launch(
        [
            sys.executable,
            "-c",
            "import json,os,sys;"
            "json.dump({k: os.environ.get(k) for k in ('TOKEN_ISSUER','KEEP_ME')}, open(sys.argv[1],'w'))",
            str(probe),
        ],
        {**environment},
    )
    deadline = time.monotonic() + 15
    while not probe.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.2)
    assert json.loads(probe.read_text()) == {"TOKEN_ISSUER": None, "KEEP_ME": "kept"}
