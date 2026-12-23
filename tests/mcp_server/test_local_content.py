"""The first start of a local install provisions arbora's own content."""

from __future__ import annotations

import pytest

from arbora.mcp_server import local_content


@pytest.fixture
def provisioned(monkeypatch):
    calls: list[str] = []

    async def provision(**kwargs):
        calls.append(kwargs["served_url"])

    monkeypatch.setattr(local_content, "provision_semantic_content", provision)
    return calls


async def _run() -> bool:
    return await local_content.provision_local_content(
        engine=None, session=None, action_policies=None, served_url="http://u/mcp"
    )


@pytest.mark.spec("ARBORA-IDENTITY-R004.3")
@pytest.mark.parametrize(
    ("login_free", "ready", "expected"),
    [(True, False, ["http://u/mcp"]), (True, True, []), (False, False, [])],
)
async def test_only_a_local_install_without_content_provisions(
    monkeypatch, provisioned, login_free, ready, expected
):
    async def content_ready(engine, session):
        return ready

    monkeypatch.setattr(local_content.anonymous, "enabled", lambda: login_free)
    monkeypatch.setattr(local_content, "_content_ready", content_ready)

    assert await _run() is bool(expected)
    assert provisioned == expected
