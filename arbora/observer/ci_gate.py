"""Pipeline run status changes as ``ci_gate`` events (ARBORA-OPS-R960.5).

:func:`changed_runs` is the pure diff of two status maps: the status each pipeline run held in
the previous batch of its stream and the entities of the batch just submitted. A run whose
status changed, or that the previous batch did not hold, is reported once.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = ["PIPELINE_RUN", "CiRun", "changed_runs", "ci_state", "emit_changes"]

#: The node type of a pipeline run entity.
PIPELINE_RUN = "core:PipelineRun"
_SUCCESS = frozenset({"success", "succeeded", "passed", "passing", "ok"})
_FAILURE = frozenset({"failure", "failed", "error", "errored", "broken"})
#: Most runs one stream's previous batch remembers.
MAX_TRACKED = 4096


@dataclass(frozen=True, slots=True)
class CiRun:
    run_id: str
    state: str
    gate: str
    repository: str


def ci_state(status: Any) -> str:
    """``success``, ``failure`` or ``running``; any other source status is ``running``."""
    text = str(status or "").strip().lower()
    return (
        "success" if text in _SUCCESS else "failure" if text in _FAILURE else "running"
    )


def _is_run(entity: Any) -> bool:
    node_type = getattr(entity, "node_type", "")
    return (
        node_type == PIPELINE_RUN or str(node_type).rsplit(":", 1)[-1] == "PipelineRun"
    )


def changed_runs(
    previous: Mapping[str, str], entities: Iterable[Any]
) -> tuple[list[CiRun], dict[str, str]]:
    """The runs whose state changed since ``previous`` and the status map to remember."""
    current = dict(previous)
    changed: list[CiRun] = []
    for entity in entities:
        if not _is_run(entity):
            continue
        properties = getattr(entity, "properties", None) or {}
        state = ci_state(properties.get("status"))
        run_id = str(entity.id)
        if current.get(run_id) != state:
            changed.append(
                CiRun(
                    run_id,
                    state,
                    str(properties.get("gate") or properties.get("name") or ""),
                    str(properties.get("repository") or ""),
                )
            )
        current[run_id] = state
    while len(current) > MAX_TRACKED:
        current.pop(next(iter(current)))
    return changed, current


def emit_changes(changed: Iterable[CiRun]) -> None:
    """One ``ci_gate`` event for each changed run."""
    from arbora.observer.emit import ObserverKind, emit

    for run in changed:
        emit(
            ObserverKind.CI_GATE,
            run.run_id,
            run.state,
            attrs={"gate": run.gate, "repository": run.repository},
        )
