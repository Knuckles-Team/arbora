"""Each shipped way to install arbora tells what it needs, and starts with it (ARBORA-DEPLOY-R010.2)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from arbora.security.anonymous import validate_startup
from tests.deployment.test_helm_extensions import CHART, SIGN_IN

pytestmark = pytest.mark.spec("ARBORA-DEPLOY-R010.2")

DEPLOY = CHART.parents[1]
#: What the documentation tells an operator to export for Compose and Swarm.
MINIMUM = {
    "ARBORA_IMAGE": "registry.example.invalid/arbora@sha256:" + "a" * 64,
    "AUTH_JWT_ISSUER": "https://idp.example.invalid",
    "AUTH_JWT_JWKS_URI": "https://idp.example.invalid/keys",
    "AUTH_JWT_AUDIENCE": "arbora",
    "KG_IDENTITY_OAUTH2": '{"token_url": "https://idp.example.invalid/token", '
    '"client_id": "arbora", "client_secret": "env://ARBORA_CLIENT_SECRET"}',
    "IDENTITY_BROKER_CLIENT_ID": "arbora-broker",
}
_VARIABLE = re.compile(r"(?<!\$)\$\{(\w+)(?::([-?])([^}]*))?\}")


def _chart(tmp_path: Path, *options: str) -> subprocess.CompletedProcess[str]:
    helm = shutil.which("helm")
    assert helm is not None, "Helm must be provisioned to run chart rendering tests"
    command = [helm, "template", "fixture", str(CHART), "--kube-version", "1.31.0"]
    command += options
    env = {**os.environ, "KUBECONFIG": os.devnull, "HELM_CACHE_HOME": str(tmp_path)}
    return subprocess.run(
        command, capture_output=True, text=True, timeout=60, check=False, env=env
    )


def _environment(path: Path, given: dict[str, str]) -> dict[str, str]:
    """The arbora service's environment, or a refusal that names the missing setting."""

    def value(match: re.Match[str]) -> str:
        name, kind, text = match.groups()
        if given.get(name):
            return given[name]
        if kind == "?":
            raise LookupError(text)
        return text or ""

    service = yaml.safe_load(path.read_text(encoding="utf-8"))["services"]["arbora"]
    _VARIABLE.sub(value, service["image"])
    return {
        name: _VARIABLE.sub(value, str(raw))
        for name, raw in service["environment"].items()
    }


def _start(monkeypatch: pytest.MonkeyPatch, environment: dict[str, str]) -> Any:
    """The settings arbora reads there, after its own start-up check of the listener."""
    from types import SimpleNamespace

    from arbora.core.settings import ArboraConfig, RuntimeConfig
    from arbora.security import anonymous
    from arbora.security.request_identity import _resolve_process_identity_source

    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", None)
    config = ArboraConfig()
    validate_startup(SimpleNamespace(host="0.0.0.0"), RuntimeConfig())
    assert _resolve_process_identity_source(config)[1]["client_id"] == "arbora"
    return config


def test_the_chart_names_every_missing_setting_in_one_sentence(tmp_path: Path) -> None:
    refused = _chart(tmp_path)
    assert refused.returncode != 0
    for name in (
        "arbora.config.AUTH_JWT_ISSUER",
        "arbora.config.AUTH_JWT_JWKS_URI",
        "arbora.config.AUTH_JWT_AUDIENCE",
        "arbora.config.KG_IDENTITY_OAUTH2",
        "identityBroker.clientId",
        "identityBroker.clientSecretRef",
    ):
        assert name in refused.stderr


def test_the_chart_starts_with_the_documented_minimum(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rendered = _chart(tmp_path, f"--values={SIGN_IN}")
    assert rendered.returncode == 0, rendered.stderr
    [settings] = [
        document["data"]
        for document in yaml.safe_load_all(rendered.stdout)
        if document
        and document["kind"] == "ConfigMap"
        and "ARBORA_AUTH_MODE" in document["data"]
    ]
    assert _start(monkeypatch, settings).auth_jwt_audience == "arbora"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AUTH_JWT_ISSUER", "http://idp.example.invalid"),
        ("AUTH_JWT_JWKS_URI", "http://idp.example.invalid/keys"),
        ("KG_AUTH_TOKEN_REF", "a-made-up-word"),
        (
            "KG_IDENTITY_OAUTH2",
            '{"client_id":"arbora","client_secret":"a-made-up-word"}',
        ),
        ("KG_IDENTITY_OAUTH2", '{"client_id":"arbora"}'),
        (
            "KG_IDENTITY_OAUTH2",
            '{"token_url":"https://idp.example.invalid/token",'
            '"client_secret_ref":"env://ARBORA_CLIENT_SECRET",'
            '"client_secret":"a-made-up-word"}',
        ),
        (
            "KG_IDENTITY_OAUTH2",
            '{"token_url":"http://idp.example.invalid/token",'
            '"client_secret":"env://ARBORA_CLIENT_SECRET"}',
        ),
        (
            "KG_IDENTITY_OAUTH2",
            '{"token_url":"http://localhost.example.invalid/token",'
            '"client_secret":"env://ARBORA_CLIENT_SECRET"}',
        ),
        (
            "KG_IDENTITY_OAUTH2",
            '{"token_url":"http://localhost:x@idp.example.invalid/token",'
            '"client_secret":"env://ARBORA_CLIENT_SECRET"}',
        ),
        ("KG_IDENTITY_OAUTH2", "a-made-up-word"),
    ],
)
def test_the_chart_refuses_an_open_address_and_a_secret_in_clear(
    tmp_path: Path, name: str, value: str
) -> None:
    setting = f"arbora.config.{name}={json.dumps(value)}"
    refused = _chart(tmp_path, f"--values={SIGN_IN}", f"--set-json={setting}")
    assert refused.returncode != 0
    assert f"arbora.config.{name}" in refused.stderr
    assert "a-made-up-word" not in refused.stderr + refused.stdout


@pytest.mark.parametrize(
    "path", ["compose/compose.yaml", "swarm/stack.yml", "ephemeral/compose.yaml"]
)
def test_compose_and_swarm_need_the_documented_minimum_and_no_more(
    path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in MINIMUM:
        with pytest.raises(LookupError, match=name):
            _environment(DEPLOY / path, {**MINIMUM, name: ""})
    config = _start(monkeypatch, _environment(DEPLOY / path, MINIMUM))
    assert config.auth_jwt_issuer == MINIMUM["AUTH_JWT_ISSUER"]
