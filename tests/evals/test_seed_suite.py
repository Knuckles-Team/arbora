"""ARBORA-FLEET-R093.4: the seed suite holds one task for each capability area."""

from __future__ import annotations

import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.evals.coverage import family_of
from arbora.evals.score import Universe, score_task
from arbora.evals.tasks import AREAS, OpCallExpect, load_suite
from arbora.evals.transcript import WRITE_TOOLS
from tests.evals._support import oracle_transcript


def _universe() -> tuple[Universe, dict[str, str]]:
    registry = get_registry()
    verbs = {op.id: op.verb.value for op in registry}
    tools = frozenset({"find", "ask", "why", "write", "act", "manage"})
    return Universe(tools=tools, ops=frozenset(verbs)), verbs


@pytest.mark.spec("ARBORA-FLEET-R093.4")
def test_every_area_has_a_task_that_passes_with_a_scripted_oracle_client() -> None:
    suite = load_suite()
    universe, verbs = _universe()
    assert set(AREAS) <= {task.area for task in suite.tasks}
    assert len({task.id for task in suite.tasks}) == len(suite.tasks)
    for task in suite.tasks:
        score = score_task(task, oracle_transcript(task, verbs, suite.digest), universe)
        assert score.first_try, (task.id, score)
        assert score.calls <= task.budget


@pytest.mark.spec("ARBORA-FLEET-R093.4")
def test_each_task_names_a_real_operation_and_each_write_previews_within_budget() -> (
    None
):
    suite = load_suite()
    _, verbs = _universe()
    writes = 0
    for task in suite.tasks:
        expect = task.expect
        if not isinstance(expect, OpCallExpect):
            continue
        assert expect.op in verbs, task.id
        assert family_of(expect.op) == task.family, task.id
        if verbs[expect.op] in WRITE_TOOLS:
            writes += 1
            # find, then the preview and its resubmit.
            assert task.budget >= 3, task.id
    assert writes >= 4
