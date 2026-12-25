"""The run journal of process runs (ARBORA-OPS-R898.5, R898.7).

Two entries per run, each written once: how it was planned and how it ended, with the
records it cites. They live in the engine key-value store in the process identity's own
key space, so arbora keeps no durable store of its own and a restart reads the same run.
A run belongs to the principal who started it; for anyone else it does not exist. The
approval of a step is not here: it is an ordinary approval item (ARBORA-OPS-R918.15).
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from arbora.access.approval_decision import length_delimited_digest

#: ``send(method, params, idempotency_key)`` to the decoded engine answer.
EngineSend = Callable[[str, dict[str, Any], str | None], Awaitable[Any]]

NAMESPACE = "process.journal"
_RUN = "run"
_DONE = "settled"
_STEPS = "steps"


@dataclass(frozen=True, slots=True)
class RunKey:
    """One run of one starter."""

    tenant: str
    owner: str
    run_id: str
    #: ``human`` or ``service``, as arbora verified the starter.
    owner_kind: str = ""

    @classmethod
    def of(
        cls, tenant: str, owner: str, idempotency_key: str, owner_kind: str = ""
    ) -> RunKey:
        """Stable per tenant, starter and key, so a replay finds its own run only."""
        digest = length_delimited_digest(tenant, owner, idempotency_key)
        return cls(tenant, owner, f"process:{digest[:32]}", owner_kind)

    def entry(self, name: str) -> str:
        return length_delimited_digest(self.tenant, self.owner, self.run_id, name)


def _record(answer: Any) -> dict[str, Any] | None:
    raw = answer.get("value") if isinstance(answer, Mapping) else None
    if raw is None:
        return None
    return dict(json.loads(raw) if isinstance(raw, (str, bytes)) else raw)


class RunJournal:
    """The planned and the settled entry of process runs."""

    def __init__(self, send: EngineSend) -> None:
        self._send = send

    async def _read(self, run: RunKey, name: str) -> dict[str, Any] | None:
        key = {"namespace": NAMESPACE, "key": run.entry(name)}
        found = _record(await self._send("KvGet", key, None))
        if found is None or (found.get("tenant"), found.get("owner")) != (
            run.tenant,
            run.owner,
        ):
            return None
        return found

    async def _write_once(
        self, run: RunKey, name: str, entry: dict[str, Any]
    ) -> dict[str, Any]:
        found = await self._read(run, name)
        if found is not None:
            return found
        record = {
            "tenant": run.tenant,
            "owner": run.owner,
            "run_id": run.run_id,
            **entry,
        }
        key = run.entry(name)
        await self._send(
            "KvCas",
            {
                "namespace": NAMESPACE,
                "key": key,
                "expected_version": 0,
                "new": json.dumps(record, sort_keys=True, separators=(",", ":")),
            },
            # One entry for each name: a second writer is refused, or repeats the same one.
            f"process-journal:{key}",
        )
        return record

    async def begin(
        self,
        run: RunKey,
        *,
        plan_digest: str,
        workflow_id: str,
        version: int,
        binding_sources: Mapping[str, str],
    ) -> dict[str, Any]:
        """Record the plan digest, the workflow and where its bindings came from."""
        return await self._write_once(
            run,
            _RUN,
            {
                "plan_digest": plan_digest,
                "workflow_id": workflow_id,
                "workflow_version": version,
                "binding_sources": dict(sorted(binding_sources.items())),
            },
        )

    async def settle(
        self,
        run: RunKey,
        *,
        status: str,
        end_reason: str,
        branch_verdicts: Sequence[str] = (),
        decision_records: Sequence[str] = (),
        approvals: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        """Record how the run ended and every verdict, decision and approval it cited."""
        return await self._write_once(
            run,
            _DONE,
            {
                "status": status,
                "end_reason": end_reason,
                "branch_verdicts": list(branch_verdicts),
                "decision_records": list(decision_records),
                "approvals": [dict(row) for row in approvals],
            },
        )

    async def keep_steps(
        self,
        run: RunKey,
        *,
        attempt: str,
        end_reason: str,
        tasks: Mapping[str, Any],
        steps: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        """Record what one attempt at a run had finished, and why it ended."""
        entry = {
            "end_reason": end_reason,
            "tasks": dict(tasks),
            "steps": [dict(step) for step in steps],
        }
        return await self._write_once(run, f"{_STEPS}:{attempt}", entry)

    async def steps(self, run: RunKey, attempt: str) -> dict[str, Any] | None:
        """The kept steps of that attempt at the starter's own run, or ``None``."""
        return await self._read(run, f"{_STEPS}:{attempt}")

    async def evidence(self, run: RunKey) -> dict[str, Any]:
        """Both entries of the starter's own run; ``None`` for one that is absent."""
        return {
            "run": await self._read(run, _RUN),
            "settled": await self._read(run, _DONE),
        }


__all__ = ["NAMESPACE", "EngineSend", "RunJournal", "RunKey"]
