"""The chart shows arbora the bypass folder of the host read-only (ARBORA-OPS-R918.29)."""

from __future__ import annotations

from typing import Any

import pytest

from tests.deployment.test_helm_extensions import _render

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.29")

IMAGE = {"image": {"digest": "sha256:" + "b" * 64}}
FOLDER = "/etc/arbora/bypass"


def _mounts(documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        mount
        for document in documents
        if document["kind"] in {"Deployment", "StatefulSet"}
        for container in document["spec"]["template"]["spec"]["containers"]
        for mount in container.get("volumeMounts", ())
        if mount["mountPath"].startswith(FOLDER)
    ]


def test_the_folder_is_mounted_whole_and_read_only(tmp_path: Any) -> None:
    values = {"arbora": IMAGE, "approvalBypass": {"enabled": True}}
    assert _mounts(_render(tmp_path, values)) == [
        {"name": "approval-bypass", "mountPath": FOLDER, "readOnly": True}
    ]


def test_without_the_setting_there_is_no_mount(tmp_path: Any) -> None:
    assert _mounts(_render(tmp_path, {"arbora": IMAGE})) == []
