"""Pipeline-run status changes become ``ci_gate`` events (ARBORA-OPS-R960.5)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from arbora.observer.emit import emit

_STATES = {
    "success": "success",
    "passed": "success",
    "failure": "failure",
    "failed": "failure",
}
#: Runs remembered per stream; the oldest are forgotten first.
MAX_REMEMBERED = 4096


def gate_state(status: Any) -> str:
    """The event state of one source status; any other status is ``running``."""
    return _STATES.get(str(status).strip().lower(), "running")


def changed_runs(
    previous: Mapping[str, str], current: Mapping[str, str]
) -> list[tuple[str, str]]:
    """``(run iri, state)`` of each run whose status differs from the last batch.

    A run with no previous status counts as changed, so a first batch emits once
    for every run.
    """
    return [
        (iri, gate_state(status))
        for iri, status in sorted(current.items())
        if previous.get(iri) != status
    ]


class CiGateObserver:
    """Remembers the last status per run and emits one event per change."""

    def __init__(self, tenant: str, emitter: Callable[..., bool] = emit) -> None:
        self._tenant = tenant
        self._emit = emitter
        self._seen: dict[tuple[str, str], dict[str, str]] = {}

    def observe(self, stream: tuple[str, str], entities: Iterable[Any]) -> int:
        """Compare the batch's ``PipelineRun`` entities with the last batch."""
        runs = {
            str(entity.id): entity
            for entity in entities
            if str(entity.node_type).rsplit(":", 1)[-1] == "PipelineRun"
        }
        if not runs:
            return 0
        current = {
            iri: str(entity.properties.get("status", ""))
            for iri, entity in runs.items()
        }
        previous = self._seen.setdefault(stream, {})
        changes = changed_runs(previous, current)
        previous.update(current)
        while len(previous) > MAX_REMEMBERED:
            previous.pop(next(iter(previous)))
        for iri, state in changes:
            props = runs[iri].properties
            self._emit(
                "ci_gate",
                subject=iri,
                state=state,
                attrs={
                    "gate": str(props.get("gate") or props.get("name") or ""),
                    "repository": str(props.get("repository") or ""),
                },
                tenant=self._tenant,
            )
        return len(changes)


class ObservedIngest:
    """An ingest service that reports pipeline-run changes after each commit."""

    def __init__(self, inner: Any, observer: CiGateObserver) -> None:
        self._inner = inner
        self._observer = observer

    async def submit(self, binding: Any, changes: Any) -> Any:
        receipt = await self._inner.submit(binding, changes)
        self._observer.observe((binding.connector, binding.stream), changes.entities)
        return receipt

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


__all__ = ["CiGateObserver", "ObservedIngest", "changed_runs", "gate_state"]
