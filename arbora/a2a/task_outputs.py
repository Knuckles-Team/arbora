"""The reply texts of recent runs that one authority keeps (ARBORA-HOST-R038.11)."""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any

from arbora.api.domain.a2a.models import A2AArtifact, A2ATextPart
from arbora.core.answer_json import written

from .run_lifecycle import _MAX_OUTPUT_CHARS

_MAX_OUTPUTS = 1024


class TaskOutputs:
    """Agent reply text of recent runs, by task id (owned by one authority).

    A WorkItem holds only the result reference; the durable record is the run's
    RunEvents in EG. This bounded view serves immediate dispatch/list projections;
    tasks/get reads the durable record rather than trusting it.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._texts: OrderedDict[str, str] = OrderedDict()

    def remember(self, task_id: str, output: Any) -> None:
        """Keep the reply text of one finished run for its task reads."""
        if not task_id or output in (None, ""):
            return
        text = output if isinstance(output, str) else written(output)
        with self._lock:
            if len(text) > _MAX_OUTPUT_CHARS:
                self._texts.pop(task_id, None)
                return
            self._texts[task_id] = text
            self._texts.move_to_end(task_id)
            while len(self._texts) > _MAX_OUTPUTS:
                self._texts.popitem(last=False)

    def forget(self, task_id: str) -> None:
        """Drop the reply text of ``task_id``."""
        with self._lock:
            self._texts.pop(task_id, None)

    def artifacts(self, task_id: str) -> list[A2AArtifact] | None:
        """The agent's reply to ``task_id`` as the task's one artifact, when known."""
        with self._lock:
            text = self._texts.get(task_id)
        if not text:
            return None
        return [
            A2AArtifact(
                artifact_id=f"{task_id}:reply",
                name="reply",
                parts=[A2ATextPart(text=text)],
            )
        ]
