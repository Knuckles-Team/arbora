"""The host checkpoint port of a native run, over the engine's checkpoint methods.

Arbora holds no checkpoint. ``EngineHostCheckpoint`` writes each checkpoint as
one engine snapshot (``PublishRunCheckpoint``) under the live claim fence and the
expected checkpoint revision, and reads it back (``GetRunCheckpoint``) rehashed.
A checkpoint of another tenant or run reads as absent. The harness resumes a run
from the content it restores (the port shape of the harness host ports).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
from collections.abc import AsyncIterator, Callable
from functools import partial
from typing import Any

from arbora.agent_runs import NativeRunContext, current_native_run
from arbora.core.call_secrets import current_secrets
from arbora.core.call_texts import beside_the_loop
from arbora.semantic_provisioning import CONTROL_GRAPH
from arbora.work_items import BEGINS_ANEW

from .run_worker import RunWorkerRefused

logger = logging.getLogger(__name__)


class CheckpointUnavailable(RuntimeError):
    """The engine cannot restore or save the checkpoint; nothing resumes from it."""


#: The kept record is one JSON object with the conversation as it is, never a text in a text.
_BEGINS, _BETWEEN, _ENDS = '{"hidden":', ',"conversation":', "}"


def _with_places(content: str) -> str:
    """The conversation, and before it where the texts are that stay hidden.

    The texts themselves stand in the conversation alone (ARBORA-A2A-R022.5.2).
    """
    secrets = current_secrets()
    places, too_many = secrets.places(content), secrets.too_many
    head = {"digest": _digest(content), "places": places, "too_many": too_many}
    said = json.dumps(head, separators=(",", ":"))
    return f"{_BEGINS}{said}{_BETWEEN}{content}{_ENDS}"


def _parted(kept: str) -> tuple[Any, str]:
    """What stands before the conversation, and the conversation, letter by letter."""
    if not kept.startswith(_BEGINS):
        raise ValueError("no places")
    head, end = json.JSONDecoder().raw_decode(kept, len(_BEGINS))
    if not (kept.startswith(_BETWEEN, end) and kept.endswith(_ENDS)):
        raise ValueError("no conversation")
    return head, kept[end + len(_BETWEEN) : -len(_ENDS)]


def _hidden_again(kept: str) -> str:
    """The conversation; its secrets are hidden again before anybody works with it."""
    try:
        head, content = _parted(kept)
        if head["digest"] != _digest(content) or type(head["too_many"]) is not bool:
            raise ValueError("the places are of another conversation")
        current_secrets().take_up(content, head["places"], head["too_many"])
    except (ValueError, KeyError, TypeError):
        # Without the text of the fault: it can hold a part of the conversation.
        reason = "the places of the secrets do not fit the kept conversation"
        raise CheckpointUnavailable(reason) from None
    return content


def _digest(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


class EngineHostCheckpoint:
    """One checkpoint transaction for an admitted native run."""

    def __init__(self, client: Any, owner: NativeRunContext) -> None:
        self._client = client
        self._owner = owner
        self._graph = owner.owner_graph or CONTROL_GRAPH
        self._revision: int | None = None
        self._known = False
        claim = owner.claim
        self._fence = {
            "worker_id": claim["lease_holder_ref"],
            "lease_epoch": claim["lease_epoch"],
            "fencing_token": claim["fencing_token"],
        }
        # The run stays the same when another claim goes on with it. Each read and write
        # names the live fence itself, so an earlier holder reaches nothing.
        self.admission_identity = _digest(
            json.dumps([owner.run_id, owner.work_item_id])
        )

    async def restore(self) -> str | None:
        """The last saved content; ``None`` when there is none or the run begins anew."""
        from medulla.generated.coordination import (
            decode_get_run_checkpoint,
            send_get_run_checkpoint,
        )

        owner = self._owner
        try:
            answer = await send_get_run_checkpoint(
                self._client,
                {
                    "request": {
                        "context_id": owner.context_id,
                        "current_claim": self._fence,
                        "run_id": owner.run_id,
                        "tenant": owner.session.tenant,
                        "work_item_id": owner.work_item_id,
                    }
                },
                self._graph,
            )
            read = decode_get_run_checkpoint(answer)
        except Exception:
            logger.warning("restore failed", exc_info=True)
            raise CheckpointUnavailable("checkpoint restore failed") from None
        self._known = True
        if read is None:
            self._revision = None
            return None
        if _digest(read.content) != read.payload_digest:
            raise CheckpointUnavailable("checkpoint content does not match its digest")
        self._revision = read.revision
        return self._taken_up(read.content)

    def _taken_up(self, content: str) -> str | None:
        """Nothing for a run that begins anew: its next save replaces ``content``."""
        if self._owner.claim.get(BEGINS_ANEW):
            return None
        return _hidden_again(content)

    async def _written(self, request: dict[str, Any]) -> Any:
        """The engine's receipt of ``request``, sent by who holds the run."""
        from medulla.generated.coordination import (
            decode_publish_run_checkpoint,
            send_publish_run_checkpoint,
        )

        worker, key = self._owner.worker, request["idempotency_key"]
        try:
            if worker is None:
                answer = await send_publish_run_checkpoint(
                    self._client, {"request": request}, self._graph, idempotency_key=key
                )
            else:
                answer = await worker.record(send_publish_run_checkpoint, request)
            return decode_publish_run_checkpoint(answer)
        except RunWorkerRefused:
            raise
        except Exception:
            logger.warning("save failed", exc_info=True)
            raise CheckpointUnavailable("checkpoint save failed") from None

    async def save(self, content: str) -> None:
        """Save ``content`` as the next revision; a concurrent writer conflicts."""
        if not self._known:
            await self.restore()
        owner = self._owner
        content = await beside_the_loop(content, partial(_with_places, content))
        digest = _digest(content)
        key = _digest(
            json.dumps(
                [
                    self.admission_identity,
                    *self._fence.values(),
                    self._revision,
                    digest,
                ]
            )
        )
        request = {
            "context_id": owner.context_id,
            "expected_revision": self._revision,
            "idempotency_key": key,
            "run_id": owner.run_id,
            "snapshot": {
                "content": content,
                "long_term": [],
                "payload_digest": digest,
                "short_term": [],
            },
            "tenant": owner.session.tenant,
            "work_item_id": owner.work_item_id,
            **self._fence,
        }
        receipt = await self._written(request)
        self._revision = receipt.revision


def _is_kept(owner: NativeRunContext, plan: Any) -> bool:
    """Whether the engine keeps the work of the run.

    What a run in the folder of a person did stands at the client.
    """
    return owner.owner_graph is not None and plan.client_transport is None


def checkpoint_store(
    engine_provider: Callable[[], Any],
) -> Callable[[Any, Any], contextlib.AbstractAsyncContextManager[Any]]:
    """The host's checkpoint binder: ``(request, plan)`` to a port, or ``None``.

    It binds only inside the trusted native run scope of the claimed WorkItem.
    Outside it, or without an engine, no checkpoint is bound and the harness
    refuses a current-run restore rather than starting a replacement run.
    """

    @contextlib.asynccontextmanager
    async def bind(
        request: Any, plan: Any
    ) -> AsyncIterator[EngineHostCheckpoint | None]:
        owner = current_native_run(request)
        engine = engine_provider()
        if owner is None or engine is None or not _is_kept(owner, plan):
            yield None
            return
        client = engine.graph_compute.for_graph(owner.owner_graph).async_client
        yield EngineHostCheckpoint(client, owner)

    return bind
