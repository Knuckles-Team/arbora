"""The chart names the identity broker's client (ARBORA-IDENTITY-R026.10)."""

from __future__ import annotations

from typing import Any

import pytest

from tests.deployment.test_helm_extensions import _render

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R026.10")

IMAGE = {"image": {"digest": "sha256:" + "b" * 64}}


def _settings(documents: list[dict[str, Any]]) -> dict[str, str]:
    """The ``IDENTITY_BROKER_*`` entries of the rendered ConfigMaps."""
    return {
        key: value
        for document in documents
        if document["kind"] == "ConfigMap"
        for key, value in document["data"].items()
        if key.startswith("IDENTITY_BROKER_")
    }


def test_the_chart_passes_the_client_and_the_reference(tmp_path: Any) -> None:
    values = {
        "arbora": IMAGE,
        "identityBroker": {
            "clientId": "arbora-broker",
            "clientSecretRef": "env://BROKER_CLIENT_SECRET",
        },
    }
    assert _settings(_render(tmp_path, values)) == {
        "IDENTITY_BROKER_CLIENT_ID": "arbora-broker",
        "IDENTITY_BROKER_CLIENT_SECRET_REF": "env://BROKER_CLIENT_SECRET",
    }


def test_the_chart_asks_for_a_missing_client(tmp_path: Any) -> None:
    broker = {"clientId": "", "clientSecretRef": ""}
    with pytest.raises(AssertionError, match="identityBroker.clientId"):
        _render(tmp_path, {"arbora": IMAGE, "identityBroker": broker})


def test_the_chart_refuses_a_secret_in_place_of_a_reference(tmp_path: Any) -> None:
    broker = {"clientId": "arbora-broker", "clientSecretRef": "synthetic-value"}
    with pytest.raises(AssertionError, match="clientSecretRef"):
        _render(tmp_path, {"arbora": IMAGE, "identityBroker": broker})
