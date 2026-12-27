"""A connector with a proven pack whose tools write and lead to nothing else."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.fleet import release_proof
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.declarations import Declarations


def asked_of_plain_writes(
    monkeypatch: pytest.MonkeyPatch, server: str, *tools: str, **more: Any
) -> AskedCalls:
    """The judgement over the pack of ``server``, whose ``tools`` are plain writes."""
    monkeypatch.setattr(release_proof, "proven_evidence", lambda _server: "evidence:1")
    held = Declarations()
    held.take_over(
        server,
        deployed=object(),
        declaration={"connector": server, "capabilities": []},
        effects={},
        consequences=dict.fromkeys(tools, ()),
        stated=dict.fromkeys(tools, "write"),
        evidence="evidence:1",
    )
    return AskedCalls(lambda _: "", held, **more)
