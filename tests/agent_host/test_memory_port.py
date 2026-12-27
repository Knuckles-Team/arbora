"""The memory of a run at the port of the harness (ARBORA-FLEET-R170.6, .7)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from meristem.host_ports import PartRefused, PartUnavailable, RunEnding

from arbora.agent_host.memory_port import MemoryOfRuns
from arbora.api.ops.memories import RECALL_OP, RECORD_OP
from arbora.core.run_sources import run_sources

DONE = RunEnding("completed", "the answer", ())
ENTRY = {"memory_id": "m-1", "author": {"kind": "person"}, "text": "tea"}


class _Host:
    """Arbora's operations, with one answer for each call."""

    def __init__(self, value: Any = None, code: str = "", **about: Any) -> None:
        self.value, self.code, self.sent = value or {}, code, []
        self.folder = about.get("folder")
        self.talk = about.get("talk")
        self.owner = SimpleNamespace(run_id="run-1", root_run=about.get("root", ""))

    async def _call(self, op_id: str, params: Any, run: str) -> dict[str, Any]:
        self.sent.append((op_id, params, run))
        if self.code:
            told = {"reason": "short_name", "next_step": "What to do."}
            return {"outcome": "refused", "refusal_code": self.code, "payload": told}
        return {"outcome": "answered", "payload": {"value": self.value}}

    async def _earlier(self, _request: Any) -> Any:
        return self.talk

    def port(self) -> MemoryOfRuns:
        return MemoryOfRuns(
            self._call, lambda: self.owner, lambda _: self.folder, self._earlier
        )


def _request(**more: Any) -> Any:
    given = {"task": "which drink", "response_format": "text", "attachments": ()}
    return SimpleNamespace(**given | more)


@pytest.mark.spec("ARBORA-FLEET-R170.6")
async def test_a_run_gets_each_memory_with_its_author() -> None:
    host = _Host({"memories": [ENTRY], "notice": "read this"})
    with run_sources("arbora", "run-1", known=True) as held:
        found = await host.port().recall(_request())
    assert found is not None and '"author": {"kind": "person"}' in found.text
    assert found.record == {"memories": ["m-1"]}
    assert held.notice == "read this"
    assert host.sent == [(RECALL_OP, {"request": "which drink"}, "run-1")]


@pytest.mark.spec("ARBORA-FLEET-R170.6")
@pytest.mark.parametrize(
    ("code", "kind"), [("POLICY_DENIED", PartRefused), ("UNAVAILABLE", PartUnavailable)]
)
async def test_a_missing_memory_says_what_to_do(code: str, kind: Any) -> None:
    with pytest.raises(kind) as missing:
        await _Host(code=code).port().recall(_request())
    assert missing.value.reason == "What to do."


@pytest.mark.spec("ARBORA-FLEET-R170.7")
@pytest.mark.parametrize(
    ("about", "request_", "status", "why"),
    [
        ({}, {}, "completed", ""),
        ({}, {}, "failed", "the run did not complete"),
        ({"root": "run-0"}, {}, "completed", "another run asked for this one"),
        ({"folder": object()}, {}, "completed", "the run worked with files"),
        ({}, {"attachments": ("a",)}, "completed", "the run worked with files"),
        ({"talk": ["before"]}, {}, "completed", "the conversation has earlier parts"),
    ],
)
async def test_the_host_says_what_speaks_against_a_result(
    about: Any, request_: Any, status: str, why: str
) -> None:
    host = _Host({"kept": not why}, **about)
    ending = RunEnding(status, DONE.output, ())
    await host.port().keep(_request(**request_), ending)
    op_id, sent, _run = host.sent[0]
    assert (op_id, sent["unfit"]) == (RECORD_OP, why)
