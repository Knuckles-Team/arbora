"""What the last event of a run says, and what its record keeps of its work."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypedDict

from arbora.work_items import run_id_of

_WORK_ITEM_PREFIX = "workitem:orchestrator:"


def refusal_part(task_id: str, claim: Any, failure: str | None) -> dict[str, Any]:
    """The event's ``message`` part that names why the run ended, if it was refused."""
    if failure is None:
        return {}
    return {"message": refusal_message(task_id, claim, failure)}


def refusal_message(task_id: str, claim: Any, reason: str) -> dict[str, Any]:
    """The last message of a run that arbora ended: the reason, and whether it had begun."""
    from arbora.api.domain.agent_host.agent_refusal import refusal_sentence

    from .run_worker import refusal_text, worker_of

    worker = worker_of(claim)
    began = claim is not None and (worker is None or worker.worked)
    text = refusal_sentence(reason) or refusal_text(reason, worked=began)
    return {
        "kind": "message",
        "role": "agent",
        "messageId": f"{task_id}:end",
        "taskId": task_id,
        "parts": [{"kind": "text", "text": text}],
    }


def note_of(failure: str | None, note: dict[str, Any] | None) -> dict[str, Any] | None:
    """What the last event of a run says beside its state."""
    return {**kept_note(note), **failure_note(failure)} or None


def kept_note(note: dict[str, Any] | None) -> dict[str, Any]:
    return note or {}


def failure_note(reason: str | None) -> dict[str, str]:
    from .event_log import FAILURE_KEY

    return {} if reason is None else {FAILURE_KEY: reason}


class KeptRun(TypedDict):
    """What a run needs to be worked on again."""

    agent_name: str
    task: str
    task_id: str
    context_id: str
    run_id: str


def kept_run(item: Mapping[str, Any]) -> KeptRun:
    """What the durable record of a run says about its work, to work on it again."""
    metadata = item["metadata"]
    route = metadata.get("a2a_route") or {}
    task_id = str(item["work_item_id"]).removeprefix(_WORK_ITEM_PREFIX)
    return {
        "agent_name": str(route.get("agent_name") or route.get("agentName") or ""),
        "task": str(metadata.get("description") or item.get("description") or ""),
        "task_id": task_id,
        "context_id": str(metadata.get("a2a_context_id") or ""),
        "run_id": run_id_of(item),
    }
