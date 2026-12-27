"""Which runs may keep a memory at all (ARBORA-FLEET-R170.7)."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import memories
from arbora.core.call_secrets import call_secrets, current_secrets
from arbora.core.memory_bounds import MemoryBounds
from arbora.core.run_sources import RunSources, note_source, run_sources
from arbora.run_origin import agent_run

pytestmark = pytest.mark.spec("ARBORA-FLEET-R170.7")


@dataclass(frozen=True)
class _Write:
    caller: Any
    idempotency_key: str = "k"


def _context(**bounds: Any) -> Any:
    config = SimpleNamespace(memory=MemoryBounds(**bounds))
    return SimpleNamespace(services={"config": config})


def _fits(run: RunSources, **bounds: Any) -> bool:
    return not memories._run_refusal(_context(**bounds), run)


def test_a_run_that_read_only_names_and_memories_may_keep() -> None:
    with run_sources("arbora", "run-1", known=True) as run:
        note_source("memories.recall", {})
        assert _fits(run)


def test_a_run_that_was_taken_up_again_keeps_nothing() -> None:
    with run_sources("arbora", "run-1", known=False) as run:
        assert not _fits(run)


def test_a_run_that_read_a_secret_keeps_nothing() -> None:
    with call_secrets(), run_sources("arbora", "run-1", known=True) as run:
        assert _fits(run)
        current_secrets().learn(["hunter-22-hunter-22"])
        assert not _fits(run)


def test_a_run_whose_folder_gave_it_a_secret_file_keeps_nothing() -> None:
    with run_sources("arbora", "run-1", known=True) as run:
        run.folder = SimpleNamespace(after_secrets=False)
        assert _fits(run)
        run.folder = SimpleNamespace(after_secrets=True)
        assert not _fits(run)


def test_a_connector_counts_only_when_the_operator_named_it() -> None:
    with run_sources("arbora", "run-1", known=True) as run:
        note_source("fleet.call", {"server": "wiki"})
        assert not _fits(run)
        assert _fits(run, connectors=("wiki",))


@pytest.mark.spec("ARBORA-FLEET-R170.15")
async def test_an_agent_without_a_known_run_writes_nothing() -> None:
    context = _Write(caller=SimpleNamespace())
    with agent_run(), pytest.raises(OperationRefused) as refused:
        await memories._write(context, "RemoveNode", {}, "remove")
    assert refused.value.details["reason"] == "author_unknown"
