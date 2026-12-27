"""The request that stops a work item."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora import work_items


@pytest.mark.spec("ARBORA-ACP-R001.11.6")
def test_a_later_stop_is_a_request_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    """The engine refuses one key with two times; the later stop ends a run without holder."""
    sent: list[dict[str, Any]] = []

    def cancel(**request: Any) -> dict[str, str]:
        sent.append(request)
        return {"outcome": "in_flight"}

    monkeypatch.setattr(work_items, "_tenant", lambda: "t")
    monkeypatch.setattr(work_items, "_sender", lambda: "ann")
    engine = SimpleNamespace(work_items=SimpleNamespace(cancel=cancel))
    monkeypatch.setattr(work_items, "_work_items", lambda one: one.work_items)
    for now in (1.0, 1.0, 2.0):
        assert work_items.request_cancel(engine, "item", now=now) == "in_flight"
    first, again, later = (one["idempotency_key"] for one in sent)
    assert first == again != later
