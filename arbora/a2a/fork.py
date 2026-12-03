"""Fork a conversation from an earlier own user turn (ARBORA-A2A-R001.3.2).

``chats.fork`` copies the authorized completed text pairs that precede one of
the caller's own user turns into a new context, appends the edited user text
and starts one new run there. ``chats.fork.get`` reads the lineage back. The
history is the conversation storage of ``ARBORA-A2A-R001.3`` and is validated
by the harness ``decode_completed_history``; Arbora adds no engine endpoint.

The source turn is the user message whose producer-issued ``messageId`` is
named, never an index or a text match. The source context is only read. The
new context id is derived from the caller and the idempotency key, so a repeat
reuses the same context and no prior effect runs again.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping
from typing import Any

from arbora.core.a2a_errors import A2AForkRefused

#: ``start_run(context_id, text, idempotency_key)`` returns the new run id.
StartRun = Callable[[str, str, str], Awaitable[str]]


def _text(message: Mapping[str, Any]) -> str | None:
    """The message's text when every part is text, else ``None``."""
    parts = message.get("parts")
    if not isinstance(parts, list) or not parts:
        return None
    texts: list[str] = []
    for part in parts:
        if not isinstance(part, Mapping) or part.get("kind", "text") != "text":
            return None
        if not isinstance(part.get("text"), str):
            return None
        texts.append(part["text"])
    return "".join(texts)


def _role(message: Mapping[str, Any]) -> str:
    return "user" if message.get("role") == "user" else "assistant"


def revision_of(tasks: list[dict[str, Any]]) -> int:
    """The context history revision: its message count, which only grows."""
    return sum(len(task.get("history") or ()) for task in tasks)


def preview_digest(prefix: list[dict[str, str]], source_text: str) -> str:
    """The digest of what the caller was shown: the kept pairs and the source turn."""
    body = json.dumps([prefix, source_text], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def _source_turn(tasks: list[dict[str, Any]], turn_id: str) -> tuple[int, str]:
    """The index of the task holding the named own user turn, and that turn's text."""
    matches = [
        (index, message)
        for index, task in enumerate(tasks)
        for message in _messages(task)
        if message.get("messageId", message.get("message_id")) == turn_id
    ]
    if len(matches) != 1 or matches[0][1].get("role") != "user":
        raise A2AForkRefused("FORK_SOURCE_NOT_OWN_USER_TURN", {})
    text = _text(matches[0][1])
    if text is None:
        raise A2AForkRefused("FORK_PREFIX_UNSUPPORTED", {})
    return matches[0][0], text


def _messages(task: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [m for m in task.get("history") or () if isinstance(m, Mapping)]


def _pair(task: Mapping[str, Any]) -> list[dict[str, str]]:
    """One completed text task as a user and assistant pair, else unsupported."""
    messages = _messages(task)
    roles = [_role(m) for m in messages]
    texts = [_text(m) for m in messages]
    done = (task.get("status") or {}).get("state") == "completed"
    if not done or roles != ["user", "assistant"] or None in texts:
        raise A2AForkRefused("FORK_PREFIX_UNSUPPORTED", {})
    return [
        {"role": role, "text": str(text)}
        for role, text in zip(roles, texts, strict=True)
    ]


def _validated(prefix: list[dict[str, str]]) -> None:
    """The harness check that the kept history is completed text turns only."""
    from meristem.harness.conversation_history import decode_completed_history

    body = {"version": 1, "phase": "completed", "run_id": "fork-source"}
    try:
        decode_completed_history(
            json.dumps({**body, "messages": prefix}), run_id="fork-target"
        )
    except ValueError:
        raise A2AForkRefused("FORK_PREFIX_UNSUPPORTED", {}) from None


def _split(
    tasks: list[dict[str, Any]], turn_id: str
) -> tuple[list[dict[str, str]], str]:
    """The completed text pairs before the source turn, and the source turn's text."""
    at, source_text = _source_turn(tasks, turn_id)
    prefix = [message for task in tasks[:at] for message in _pair(task)]
    if prefix:
        _validated(prefix)
    return prefix, source_text


def _fingerprint(params: Mapping[str, Any]) -> str:
    keys = ("source_context_id", "source_turn_id", "source_revision", "edited_text")
    body = json.dumps([params[k] for k in keys], separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def _forked_context_id(tenant: str, principal: str, key: str) -> str:
    seed = "\0".join(("fork", tenant, principal, key))
    return "a2a-context-" + hashlib.sha256(seed.encode()).hexdigest()


def _record(context_id: str, params: Mapping[str, Any], run_id: str) -> dict[str, Any]:
    return {
        "context_id": context_id,
        "lineage": {
            "source_context_id": params["source_context_id"],
            "source_turn_id": params["source_turn_id"],
            "source_revision": params["source_revision"],
        },
        "run_id": run_id,
    }


async def _copy_prefix(
    storage: Any, context_id: str, prefix: list[dict[str, str]]
) -> None:
    for user, agent in zip(prefix[::2], prefix[1::2], strict=True):
        task = await storage.submit_task(context_id, _message("user", user["text"]))
        await storage.update_task(
            task["id"], "completed", new_messages=[_message("agent", agent["text"])]
        )


def _message(role: str, text: str) -> dict[str, Any]:
    return {
        "kind": "message",
        "role": role,
        "messageId": str(uuid.uuid4()),
        "parts": [{"kind": "text", "text": text}],
    }


@contextlib.contextmanager
def _as_caller(session: Any) -> Iterator[None]:
    """Run the storage and run start as the verified caller when it has a session."""
    if session is None:
        yield
        return
    from arbora.security.session import use_session

    with use_session(session):
        yield


class ConversationForks:
    """The fork operations over the caller-scoped conversation storage."""

    def __init__(self, storage: Any, start_run: StartRun) -> None:
        self._storage = storage
        self._start_run = start_run

    async def fork(
        self, params: Mapping[str, Any], *, tenant: str, principal: str, session: Any
    ) -> dict[str, Any]:
        """Fork one own user turn; a repeat of the same key returns the stored result."""
        with _as_caller(session):
            return await self._fork(params, tenant, principal)

    async def get(self, context_id: str, *, session: Any) -> dict[str, Any]:
        """The lineage and run of a forked context the caller owns."""
        record = None
        with _as_caller(session):
            if await self._storage.context_tasks(context_id) is not None:
                record = await self._storage.read_record(f"fork-{context_id}")
        if record is None:
            raise A2AForkRefused("NOT_FOUND", {})
        return dict(record)

    async def _fork(
        self, params: Mapping[str, Any], tenant: str, principal: str
    ) -> dict[str, Any]:
        storage = self._storage
        key = params["idempotency_key"]
        reservation = f"fork-key-{hashlib.sha256(key.encode()).hexdigest()}"
        stored = await storage.read_record(reservation)
        if stored is not None:
            return _replay(stored, _fingerprint(params))
        tasks = await storage.context_tasks(params["source_context_id"])
        if tasks is None:
            raise A2AForkRefused("NOT_FOUND", {})  # a foreign context answers as absent
        prefix, source_text = _split(tasks, params["source_turn_id"])
        if (
            revision_of(tasks) != params["source_revision"]
            or preview_digest(prefix, source_text) != params["preview_digest"]
        ):
            raise A2AForkRefused("STALE_REVISION", {"field": "source_revision"})
        new_id = _forked_context_id(tenant, principal, key)
        claim = {
            "fingerprint": _fingerprint(params),
            "context_id": new_id,
            "result": None,
        }
        if not await storage.claim_record(reservation, claim):
            stored = await storage.read_record(reservation)
            return _replay(stored, claim["fingerprint"])
        await _copy_prefix(storage, new_id, prefix)
        run_id = await self._start_run(new_id, params["edited_text"], key)
        result = _record(new_id, params, run_id)
        await storage.replace_record(reservation, {**claim, "result": result})
        await storage.replace_record(f"fork-{new_id}", result)
        return result


def _replay(stored: Any, fingerprint: str) -> dict[str, Any]:
    if not isinstance(stored, Mapping) or stored.get("fingerprint") != fingerprint:
        raise A2AForkRefused("IDEMPOTENCY_CONFLICT", {})
    if stored.get("result") is None:
        raise A2AForkRefused("UNAVAILABLE", {"reason": "fork in progress"})
    return dict(stored["result"])


def fork_run_starter(service: Any) -> StartRun:
    """Start one run for the forked context through the A2A service."""

    async def start(context_id: str, text: str, key: str) -> str:
        task = await service.send_message(
            message={
                "kind": "message",
                "role": "user",
                "messageId": str(uuid.uuid4()),
                "contextId": context_id,
                "parts": [{"kind": "text", "text": text}],
            },
            idempotency_key=key,
            blocking=False,
        )
        return str(task.id)

    return start


__all__ = [
    "ConversationForks",
    "fork_run_starter",
    "preview_digest",
    "revision_of",
]
