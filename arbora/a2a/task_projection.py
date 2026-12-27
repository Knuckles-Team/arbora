"""Projecting a WorkItem to an A2A task: the persisted reply and the list cursor (ARBORA-HOST-R038.11)."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable as _Callable
from collections.abc import Mapping
from datetime import UTC, datetime
from operator import itemgetter
from types import MappingProxyType
from typing import Any, cast

from arbora.a2a.run_lifecycle import _MAX_OUTPUT_CHARS
from arbora.a2a.run_waits import pages_of, waiting_message
from arbora.a2a.run_worker import INTERRUPTED
from arbora.api.domain.a2a.models import (
    A2AArtifact,
    A2AReplyUnavailable,
    A2ATask,
    A2ATaskState,
    A2ATaskStatus,
    A2ATextPart,
)
from arbora.core.a2a_errors import A2AInvalid
from arbora.core.tree_budget import began_with
from arbora.core.work_item_status import WorkItemStatus
from arbora.work_items import waits_of

logger = logging.getLogger(__name__)


_STATE_MAP: Mapping[str, A2ATaskState] = MappingProxyType(
    {
        WorkItemStatus.SUBMITTED: A2ATaskState.SUBMITTED,
        WorkItemStatus.READY: A2ATaskState.SUBMITTED,
        WorkItemStatus.LEASED: A2ATaskState.WORKING,
        WorkItemStatus.RUNNING: A2ATaskState.WORKING,
        WorkItemStatus.SUCCEEDED: A2ATaskState.COMPLETED,
        WorkItemStatus.FAILED: A2ATaskState.FAILED,
        WorkItemStatus.CANCELLED: A2ATaskState.CANCELED,
        WorkItemStatus.DEAD_LETTER: A2ATaskState.FAILED,
    }
)


#: The failure code of a terminal WorkItem that carries none of its own.
_STATUS_ERROR = MappingProxyType(
    # The engine gives up a run whose workers all died, the last one while it ended it.
    {"failed": "FAILED", "dead_letter": INTERRUPTED, "cancelled": "CANCELLED"}
)


#: The ids of agent tasks begin with it.
TASK_PREFIX = "a2a-"


def task_id_of(tenant: str, owner_ref: str, key: str) -> str:
    """The id of the task that ``owner_ref`` starts with the key ``key``."""
    return TASK_PREFIX + _digest({"tenant": tenant, "owner": owner_ref, "key": key})


def _made_of(metadata: Mapping[str, Any]) -> dict[str, Any]:
    """What a run was made of: a template, a graph, a step in the graph of another run, or
    what an ended run had left.

    Empty for any other run.
    """
    from arbora.a2a.agent_start import TEMPLATE_KEY
    from arbora.a2a.agent_steps import (
        GOES_ON_KEY,
        GRAPH_KEY,
        PARENT_KEY,
        shown_graph,
    )
    from arbora.a2a.choice import CHOICE_KEY
    from arbora.a2a.model_choice import MODEL_KEY

    made_of = {
        "template": metadata.get(TEMPLATE_KEY),
        "graph": shown_graph(metadata.get(GRAPH_KEY)),
        "parent": metadata.get(PARENT_KEY),
        "choice": metadata.get(CHOICE_KEY),
        "model": metadata.get(MODEL_KEY),
        "goesOnFrom": metadata.get(GOES_ON_KEY),
    }
    return dict(filter(itemgetter(1), made_of.items()))


def _gaps_of(metadata: Mapping[str, Any]) -> dict[str, bool]:
    """Whether an event of the run could not be stored; empty when all are there."""
    from arbora.a2a.event_log import EVENTS_LOST_KEY

    return {"eventsIncomplete": True} if metadata.get(EVENTS_LOST_KEY) is True else {}


def _task_record_facts(
    item: dict[str, Any], metadata: dict[str, Any]
) -> dict[str, Any]:
    """The step count, update time and failure code of one task (ARBORA-OPS-R967)."""
    from arbora.a2a.agent_start import BUDGET_KEY
    from arbora.a2a.event_log import EVENT_SEQ_KEY, FAILURE_KEY

    seq = metadata.get(EVENT_SEQ_KEY)
    updated = item.get("updated_at_ms")
    marker = metadata.get(FAILURE_KEY)
    status = str(item.get("status") or "")
    code = marker if isinstance(marker, str) and marker else _STATUS_ERROR.get(status)
    return {
        "step": seq if type(seq) is int and seq >= 0 else 0,
        "updatedAtMs": updated if type(updated) is int and updated >= 0 else None,
        "errorCode": code,
        "budget": began_with(metadata.get(BUDGET_KEY)),
        **_gaps_of(metadata),
        **_made_of(metadata),
    }


class _ReplyUnavailable(RuntimeError):
    def __init__(self, reason: Any) -> None:
        super().__init__("durable A2A reply is unavailable")
        self.availability = A2AReplyUnavailable(reason=reason)


def _digest(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _replying_status(status: Any, *, allow_absent: bool = False) -> bool:
    """Whether a run's result status is one whose terminal event carries a reply."""
    from arbora.agent_runs import replying_run_statuses

    return (status is None and allow_absent) or status in replying_run_statuses()


def _reply_artifacts(task_id: str, text: str) -> list[A2AArtifact] | None:
    """The reply of a run as the one artifact of its task; none without a text."""
    if not text:
        return None
    parts = [A2ATextPart(text=text)]
    return [A2AArtifact(artifact_id=f"{task_id}:reply", name="reply", parts=parts)]


def _waits_facts(item: Mapping[str, Any]) -> dict[str, Any]:
    """What a held run waits for; only its person decides, on the page of arbora."""
    waits = _open_questions(item)
    return {"waitsFor": pages_of(waits)} if waits else {}


def _open_questions(item: Mapping[str, Any]) -> Mapping[str, Any]:
    return waits_of(item) if item.get("status") in ("leased", "running") else {}


def _question_shown(
    item: Mapping[str, Any], task_id: str, context_id: str
) -> dict[str, Any] | None:
    """The same words as in the event, for a client that asked for the answer at once."""
    waits = _open_questions(item)
    return waiting_message(waits, task_id, context_id) if waits else None


def _shown_state(item: Mapping[str, Any], state: A2ATaskState) -> A2ATaskState:
    """The state of the run, or that it waits for its person."""
    return A2ATaskState.INPUT_REQUIRED if _waits_facts(item) else state


class TaskProjection:
    """Projects a stored WorkItem and its reply to the A2A task shape.

    Built from the shared state and the calls it needs, with no reference to
    the authority that owns that state."""

    def __init__(
        self,
        *,
        engine: _Callable[..., Any],
        work_item_id: _Callable[..., Any],
        outputs: Any,
    ) -> None:
        self._engine = engine
        self._work_item_id = work_item_id
        self.outputs = outputs

    def held_task(self, item: dict[str, Any], *, task_id: str) -> A2ATask:
        """The task of ``item``, with the reply of a succeeded run."""
        return self._project(
            item, task_id=task_id, artifacts=self.outputs.artifacts(task_id)
        )

    def _project(
        self,
        item: dict[str, Any],
        *,
        task_id: str,
        artifacts: list[A2AArtifact] | None = None,
    ) -> A2ATask:
        raw_state = str(item.get("status") or "")
        state = _shown_state(item, self._state_of(item, raw_state))
        metadata = item.get("metadata")
        if not isinstance(metadata, dict):
            raise RuntimeError("canonical WorkItem lacks A2A metadata")
        context_id = str(metadata.get("a2a_context_id") or "")
        return A2ATask(
            id=task_id,
            context_id=context_id,
            status=A2ATaskStatus(
                state=state,
                timestamp=TaskProjection._item_timestamp(item),
                message=_question_shown(item, task_id, context_id),
            ),
            artifacts=artifacts if raw_state == "succeeded" else None,
            metadata={"arbora": self._public_metadata(item, metadata, task_id)},
        )

    @staticmethod
    def _state_of(item: dict[str, Any], raw_state: str) -> Any:
        """The A2A state of a canonical WorkItem status."""
        from .event_log import terminal_state

        state = (
            A2ATaskState.FAILED
            if terminal_state(item) == "failed" and raw_state == "cancelled"
            else _STATE_MAP.get(raw_state)
        )
        if state is None:
            raise RuntimeError("canonical WorkItem has an invalid A2A state")
        return state

    @staticmethod
    def _item_timestamp(item: dict[str, Any]) -> str | None:
        """The timestamp of the last update of a canonical WorkItem."""
        return TaskProjection._timestamp(
            item["updated_at_ms"] / 1000
            if isinstance(item.get("updated_at_ms"), (int, float))
            else item.get("updated_at")
        )

    def _public_metadata(
        self, item: dict[str, Any], metadata: dict[str, Any], task_id: str
    ) -> dict[str, Any]:
        """The public ``arbora`` block of a task: authority ref, run id and route."""
        from arbora.observability.trace_ontology import (
            trace_id as canonical_trace_id,
        )

        route = metadata.get("a2a_route")
        run_id = str(metadata.get("a2a_run_id") or task_id)
        return {
            "taskAuthorityRef": str(
                item.get("work_item_id") or self._work_item_id(task_id)
            ),
            "runId": run_id,
            "routing": route if isinstance(route, dict) else {},
            "runTraceRef": canonical_trace_id(run_id),
            **_waits_facts(item),
            **_task_record_facts(item, metadata),
        }

    @staticmethod
    def _read_reply_payload(payload: Any, task_id: str) -> Any:
        """Decode the bounded durable payload before validating its identity."""
        from arbora.agent_runs import MAX_RUN_EVENT_PAYLOAD_BYTES

        if not isinstance(payload, str):
            raise RuntimeError("durable A2A reply is unavailable")
        try:
            if len(payload.encode("utf-8")) > MAX_RUN_EVENT_PAYLOAD_BYTES:
                raise ValueError("run event exceeds its payload bound")
            event = json.loads(payload)
        except (ValueError, UnicodeError) as exc:
            raise RuntimeError("durable A2A reply is unavailable") from exc
        TaskProjection._check_reply_marker(event, task_id)
        return event

    @staticmethod
    def _check_reply_marker(event: Any, task_id: str) -> None:
        """Refuse malformed markers before exposing a typed availability reason."""
        from arbora.agent_runs import RUN_EVENT_PAYLOAD_ERROR_SCHEMA

        if (
            isinstance(event, dict)
            and event.get("schema") == RUN_EVENT_PAYLOAD_ERROR_SCHEMA
        ):
            error = event.get("payload_error")
            if not (
                event.get("type") == "graph_complete"
                and event.get("run_id") == task_id
                and set(event)
                <= {"schema", "type", "run_id", "step", "status", "payload_error"}
                and type(event.get("step")) is int
                and 0 <= event["step"] <= 2**63 - 1
            ):
                raise RuntimeError("durable A2A reply is unavailable")
            TaskProjection._raise_reply_marker(event, error)

    @staticmethod
    def _raise_reply_marker(event: dict[str, Any], error: Any) -> None:
        """Validate marker details before raising their typed refusal."""
        from arbora.agent_runs import MAX_RUN_EVENT_PAYLOAD_BYTES

        if not (
            isinstance(error, dict)
            and set(error) == {"code", "max_bytes"}
            and type(error["max_bytes"]) is int
            and error["max_bytes"] == MAX_RUN_EVENT_PAYLOAD_BYTES
            and isinstance(error["code"], str)
            and _replying_status(event.get("status"), allow_absent=True)
            and error["code"] in {"payload_too_large", "payload_serialization_failed"}
        ):
            raise RuntimeError("durable A2A reply is unavailable")
        raise _ReplyUnavailable(error["code"])

    @staticmethod
    def _reply_text(event: Any, task_id: str) -> str:
        """Accept output only from the matching successful terminal run."""
        result = event.get("result") if isinstance(event, dict) else None
        if not (
            isinstance(event, dict)
            and event.get("type") == "graph_complete"
            and event.get("run_id") == task_id
            and isinstance(result, dict)
            and result.get("run_id") == task_id
            and _replying_status(result.get("status"))
            and isinstance(result.get("output"), str)
        ):
            raise RuntimeError("durable A2A reply is unavailable")
        return cast(str, result["output"])

    def _persisted_artifacts(
        self, task_id: str, *, item: dict[str, Any]
    ) -> list[A2AArtifact] | None:
        """Read an existing terminal payload, never reconstruct a receipt."""
        return _reply_artifacts(task_id, self._stored_reply(task_id, item))

    def _stored_reply(self, task_id: str, item: dict[str, Any]) -> str:
        """The text of the reply that the run stored; empty when it stored none."""
        if item.get("status") != "succeeded":
            return ""
        from arbora.run_records import read_run_records

        run_id = str(item.get("metadata", {}).get("a2a_run_id") or task_id)
        engine, _work_engine = self._engine()
        rows, _reader = read_run_records(
            engine,
            item,
            "e.task_id = $run_id AND e.event_type = $event_type",
            "e.payload AS payload LIMIT 2",
            {"run_id": run_id, "event_type": "graph_complete"},
        )
        if rows == []:
            return ""
        if not isinstance(rows, list) or len(rows) != 1:
            raise RuntimeError("durable A2A reply is unavailable")
        row = rows[0]
        payload = row.get("payload") if isinstance(row, dict) else None
        event = self._read_reply_payload(payload, run_id)
        text = self._reply_text(event, run_id)
        if len(text) > _MAX_OUTPUT_CHARS:
            raise _ReplyUnavailable("reply_too_large")
        return text

    @staticmethod
    def _timestamp(value: Any) -> str | None:
        if value in (None, ""):
            return None
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value), tz=UTC).isoformat()
        rendered = str(value).strip()
        return rendered or None

    @staticmethod
    def _cursor(owner_ref: str, tenant: str, native_cursor: str) -> str:
        return f"{_digest({'tenant': tenant, 'owner': owner_ref, 'cursor': native_cursor})}.{native_cursor}"

    @classmethod
    def _decode_cursor(
        cls, cursor: str | None, *, owner_ref: str, tenant: str
    ) -> str | None:
        if cursor is None:
            return None
        digest, separator, native_cursor = cursor.partition(".")
        if (
            not separator
            or not native_cursor
            or digest
            != _digest({"tenant": tenant, "owner": owner_ref, "cursor": native_cursor})
        ):
            raise A2AInvalid("cursor_invalid", field="cursor")
        return native_cursor

    @staticmethod
    def _validated_list_page(
        page: Any, limit: int, native_cursor: str | None
    ) -> tuple[list[Any], str | None]:
        """Validate bounded native rows and forward-only continuation together."""
        if not isinstance(page, dict) or not isinstance(page.get("items"), list):
            raise RuntimeError("canonical WorkItem list returned invalid data")
        rows = page["items"]
        continuation = page.get("next_cursor")
        if len(rows) > limit or (
            continuation is not None
            and (
                not isinstance(continuation, str)
                or not continuation
                or continuation == native_cursor
            )
        ):
            raise RuntimeError("canonical WorkItem list returned invalid data")
        return rows, continuation
