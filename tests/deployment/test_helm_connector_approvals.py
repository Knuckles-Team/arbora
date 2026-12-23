"""The chart gives each connector an identity of its own for approvals (ARBORA-FLEET-R103.3)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.security.connector_identity import (
    CONNECTOR_IDENTITIES_FILE,
    connector_identities,
)
from tests.deployment.test_helm_extensions import (
    CHART,
    NAMESPACE,
    SIGN_IN,
    _extension,
    _render,
)

pytestmark = pytest.mark.spec("ARBORA-FLEET-R103.3")

APPROVALS = {
    "enabled": True,
    "url": "https://arbora.example.test",
    "tenant": "tenant-a",
    "issuer": "https://cluster.example.test",
    "jwksUri": "https://cluster.example.test/openid/v1/jwks",
    "dispatcher": "arbora-host",
    "dispatcherIssuer": "https://id.example.test",
    "dispatcherTenant": "tenant-a",
}


def _values(**changes: Any) -> dict[str, Any]:
    return {
        "arbora": {"image": {"digest": "sha256:" + "b" * 64}},
        "connectorApprovals": APPROVALS,
        "connectors": [
            {**_extension("files", 9001), "package": "files-connector"},
            _extension("plain", 9002),
        ],
        **changes,
    }


def _named(documents: list[dict[str, Any]], kind: str, suffix: str) -> dict[str, Any]:
    (found,) = [
        item
        for item in documents
        if item["kind"] == kind and item["metadata"]["name"].endswith(suffix)
    ]
    return found


def _pod(documents: list[dict[str, Any]], suffix: str) -> dict[str, Any]:
    return _named(documents, "Deployment", suffix)["spec"]["template"]["spec"]


def _environment(pod: dict[str, Any]) -> dict[str, str]:
    return {e["name"]: e["value"] for e in pod["containers"][0].get("env", [])}


def test_a_connector_with_a_package_gets_an_account_and_a_short_token(
    tmp_path: Path,
) -> None:
    documents = _render(tmp_path, _values())
    pod = _pod(documents, "-files")
    account = _named(documents, "ServiceAccount", "-files")
    assert pod["serviceAccountName"] == account["metadata"]["name"]
    assert pod["automountServiceAccountToken"] is False
    (volume,) = [v for v in pod["volumes"] if v["name"] == "approval-token"]
    (source,) = volume["projected"]["sources"]
    assert source["serviceAccountToken"] == {
        "path": "token",
        "audience": "arbora-redeem",
        "expirationSeconds": 600,
    }
    assert _environment(pod) == {
        "CONNECTOR_APPROVAL_URL": APPROVALS["url"],
        "CONNECTOR_APPROVAL_CONNECTOR": "files",
        "CONNECTOR_APPROVAL_DISPATCHER": APPROVALS["dispatcher"],
        "CONNECTOR_APPROVAL_DISPATCHER_ISSUER": APPROVALS["dispatcherIssuer"],
        "CONNECTOR_APPROVAL_DISPATCHER_TENANT": APPROVALS["dispatcherTenant"],
        "CONNECTOR_APPROVAL_TOKEN_FILE": "/var/run/arbora-approval/token",
    }


def test_a_connector_without_a_package_gets_no_identity(tmp_path: Path) -> None:
    documents = _render(tmp_path, _values())
    pod = _pod(documents, "-plain")
    assert _environment(pod) == {}
    assert [volume["name"] for volume in pod["volumes"]] == ["tmp"]
    accounts = {
        item["metadata"]["name"]
        for item in documents
        if item["kind"] == "ServiceAccount"
    }
    assert pod["serviceAccountName"] in accounts
    assert pod["serviceAccountName"] != _pod(documents, "-files")["serviceAccountName"]


def test_arbora_reads_the_identities_that_the_chart_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    documents = _render(tmp_path, _values())
    text = _named(documents, "ConfigMap", "-connector-identities")["data"]
    path = tmp_path / "identities.json"
    path.write_text(text["identities.json"], encoding="utf-8")
    monkeypatch.setenv(CONNECTOR_IDENTITIES_FILE, str(path))
    identities = connector_identities(RuntimeConfig())
    assert identities is not None
    entry = identities.entry("tenant-a", "files")
    assert entry is not None
    account = _pod(documents, "-files")["serviceAccountName"]
    assert entry.subject == f"system:serviceaccount:{NAMESPACE}:{account}"
    assert entry.package == "files-connector"
    assert identities.entry("tenant-a", "plain") is None
    config = _named(documents, "ConfigMap", "-arbora")["data"]
    mounts = _pod(documents, "-arbora")["containers"][0]["volumeMounts"]
    folder = os.path.dirname(config[CONNECTOR_IDENTITIES_FILE])
    assert folder in {mount["mountPath"] for mount in mounts}


def test_nothing_changes_while_it_is_switched_off(tmp_path: Path) -> None:
    documents = _render(
        tmp_path, _values(connectorApprovals={**APPROVALS, "enabled": False})
    )
    text = json.dumps(documents)
    assert "CONNECTOR_APPROVAL_" not in text
    assert CONNECTOR_IDENTITIES_FILE not in text


@pytest.mark.parametrize(
    "changes",
    [
        {"connectorApprovals": {**APPROVALS, "url": "http://arbora.example.test"}},
        {"connectorApprovals": {**APPROVALS, "issuer": ""}},
        {
            "connectors": [
                {
                    **_extension("files", 9001),
                    "package": "files-connector",
                    "env": {"CONNECTOR_APPROVAL_CONNECTOR": "mail"},
                }
            ]
        },
    ],
    ids=["plain-http", "no-issuer", "own-setting"],
)
def test_an_open_or_incomplete_declaration_does_not_render(
    tmp_path: Path, changes: dict[str, Any]
) -> None:
    helm = shutil.which("helm")
    assert helm is not None, "Helm must be provisioned to run chart rendering tests"
    values = tmp_path / "values.json"
    values.write_text(json.dumps(_values(**changes)), encoding="utf-8")
    command = [helm, "template", "fixture", str(CHART), "--values", str(SIGN_IN)]
    command += ["--values", str(values)]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env={**os.environ, "KUBECONFIG": os.devnull},
    )
    assert result.returncode != 0
