"""Two processes provision the same content at a first start; both end well."""

from __future__ import annotations

from typing import Any

import pytest

from arbora import semantic_provisioning
from arbora.semantic_provisioning import _project_and_attach

pytestmark = pytest.mark.spec("ARBORA-DEPLOY-R019.3")

HEAD = {"tenant_id": "local", "graph": "tenant__local", "connector": "arbora"}


def _engine(monkeypatch: pytest.MonkeyPatch, *, attached_by_the_other: bool) -> None:
    """The head is not attached before the attach; the engine refuses the attach."""
    looks = iter((False, attached_by_the_other))

    async def applied(*_: Any, **__: Any) -> str:
        return "applied"

    async def attached(*_: Any, **__: Any) -> bool:
        return next(looks)

    async def refuse(*_: Any, **__: Any) -> Any:
        raise RuntimeError("SCHEMA_SOURCE_REGRESSION")

    monkeypatch.setattr(semantic_provisioning, "_await_projection", applied)
    monkeypatch.setattr(semantic_provisioning, "_attached_at_head", attached)
    monkeypatch.setattr("medulla.generated.reasoning.send_graph_schema", refuse)


async def test_the_second_writer_accepts_the_head_the_first_one_attached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _engine(monkeypatch, attached_by_the_other=True)
    assert await _project_and_attach(None, **HEAD) is None


async def test_a_refused_attach_stays_a_fault_when_the_head_is_not_attached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _engine(monkeypatch, attached_by_the_other=False)
    with pytest.raises(RuntimeError, match="SCHEMA_SOURCE_REGRESSION"):
        await _project_and_attach(None, **HEAD)
