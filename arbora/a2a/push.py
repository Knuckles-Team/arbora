"""Durable push notifications for A2A tasks (ARBORA-A2A-R013).

Arbora keeps no queue and no delivery state. A caller registers a webhook for a
task (``register_push_target``); the target is stored in the task WorkItem's
metadata. When the task reaches a terminal state the authority calls
``enqueue``, which submits one engine WorkItem of kind ``a2a_push`` per target.
``PushDeliveryService`` claims those items, posts the signed A2A task JSON and
commits the outcome. A failed delivery is deferred with exponential backoff on
the injected clock; after the last attempt the item is committed failed with
``PUSH_DEAD_LETTER``. No delivery goes to a private or loopback address unless
its host is allowlisted in ``A2A_PUSH_ALLOWED_PRIVATE_HOSTS``.

Arbora makes a random key for each registration and signs with it; the answer to the
registration shows it once. A caller may also hand in a token of their own for their
receiver. Both are kept as a secret of that person, bound to that receiver, and only the
handle lies in the target. A caller never names a secret of this installation, and nothing
is signed with the token (ARBORA-A2A-R013.6).
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import secrets
import socket
import time
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

from arbora import work_items
from arbora.api.domain.a2a.models import A2APushTarget
from arbora.core.a2a_errors import A2AInvalid, A2ARefusal
from arbora.core.agent_names import OWN_WORK_SCOPE
from arbora.messaging.webhook_delivery import (
    canonical_body,
    clamp_setting,
    judged_post,
    named_push_hosts,
    sign_payload,
)
from arbora.security.person_secrets import PersonSecrets
from arbora.security.session import use_session

__all__ = [
    "PUSH_KIND",
    "PushDeliveryService",
    "PushDeliveryWorker",
    "PushRefused",
    "PushSettings",
    "TARGETS_KEY",
    "validate_push_url",
]

logger = logging.getLogger(__name__)

PUSH_KIND = "a2a_push"
_TASK_KIND = "orchestrator_task"
TARGETS_KEY = "a2a_push_targets"
DEAD_LETTER = "PUSH_DEAD_LETTER"
#: A target that names a secret of the installation; it is never resolved.
MAX_TARGETS = 8
#: ``token_ref`` is the reference of an old target; it only says why nothing is sent.
_TOKEN_FIELDS = ("token_handle", "token_ref")
_LEASE_S = 60.0
_PAGE = 100
_CAS_TRIES = 3
TOKEN_REFERENCE = "PUSH_TOKEN_REFERENCE_REFUSED"
DEFAULT_POLL_INTERVAL_S = 5.0

#: ``(default, (low, high))`` per configuration key.
MAX_ATTEMPTS = (5, (1, 20))
BACKOFF_BASE_S = (5, (1, 300))
BACKOFF_CAP_S = (600, (5, 3600))
TIMEOUT_S = (10, (1, 60))

_SUCCEEDED = MappingProxyType({"outcome": "succeeded"})
_PERSONS = PersonSecrets()

Resolver = Callable[[str], Iterable[str]]
HttpPost = Callable[[str, str, dict[str, Any], dict[str, str]], int]


class PushRefused(A2AInvalid):
    """A push target that arbora does not take; ``reason`` is a closed code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason, field="url")


class A2AStillChanging(A2ARefusal):
    """Others changed the task each time; nothing was changed, so try again."""

    def details(self) -> dict[str, Any]:
        return {"reason": "task_is_changing", "retry_after_s": 1}


def _config_id(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:32]


def _id_of(target: Mapping[str, Any]) -> str:
    return str(target.get("id") or _config_id(str(target.get("url"))))


def _same_target(one: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    """One address and one name stand once on a task."""
    return one.get("url") == other.get("url") or _id_of(one) == _id_of(other)


def _resolve(host: str) -> Iterable[str]:
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _is_private(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    mapped = getattr(ip, "ipv4_mapped", None)
    return not (mapped or ip).is_global


def validate_push_url(
    url: str,
    *,
    allowed_private_hosts: Iterable[str] = (),
    resolve: Resolver = _resolve,
) -> str:
    """The host of an acceptable push URL, or ``PushRefused``.

    ``PUSH_URL_INVALID``: not https, longer than 2048 characters, carrying
    credentials, or unresolvable. ``PUSH_TARGET_PRIVATE``: any resolved address
    is private, loopback or link-local, and the host is not allowlisted.
    """
    if len(url) > 2048:
        raise PushRefused("PUSH_URL_INVALID")
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        parts.port  # noqa: B018 - raises ValueError for a malformed port
    except ValueError:
        raise PushRefused("PUSH_URL_INVALID") from None
    if parts.scheme != "https" or not host or parts.username or parts.password:
        raise PushRefused("PUSH_URL_INVALID")
    allowed = {entry.strip().lower() for entry in allowed_private_hosts}
    try:
        addresses = [host] if _is_ip(host) else list(resolve(host))
    except OSError:
        raise PushRefused("PUSH_URL_INVALID") from None
    if not addresses:
        raise PushRefused("PUSH_URL_INVALID")
    if host not in allowed and any(_is_private(address) for address in addresses):
        raise PushRefused("PUSH_TARGET_PRIVATE")
    return host


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class PushSettings:
    """The retry limits and the private-host allowlist, from configuration."""

    max_attempts: int = 5
    backoff_base_s: int = 5
    backoff_cap_s: int = 600
    timeout_s: int = 10
    allowed_private_hosts: tuple[str, ...] = ()

    @classmethod
    def from_config(cls) -> PushSettings:
        from arbora.core.environment import read_env

        def number(name: str, spec: tuple[Any, tuple[Any, Any]]) -> int:
            return int(clamp_setting(read_env(name), spec))

        return cls(
            max_attempts=number("A2A_PUSH_MAX_ATTEMPTS", MAX_ATTEMPTS),
            backoff_base_s=number("A2A_PUSH_BACKOFF_BASE_S", BACKOFF_BASE_S),
            backoff_cap_s=number("A2A_PUSH_BACKOFF_CAP_S", BACKOFF_CAP_S),
            timeout_s=number("A2A_PUSH_TIMEOUT_S", TIMEOUT_S),
            allowed_private_hosts=named_push_hosts(),
        )


def _item_key(task: Any, state: str, target: Mapping[str, Any]) -> str:
    """One notification for each registration of a receiver and state of a task."""
    said = [task, state, target["url"], target.get("token_handle")]
    text = json.dumps(said, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _token_fields(target: Mapping[str, Any]) -> dict[str, Any]:
    return {name: target[name] for name in _TOKEN_FIELDS if target.get(name)}


class PushDeliveryWorker:
    """Registers push targets, enqueues terminal pushes and delivers them.

    It implements ``A2APushNotificationAuthority``: the card advertises push
    only while one is wired.
    """

    def __init__(
        self,
        authority: Any,
        *,
        settings: PushSettings | None = None,
        clock: Callable[[], float] = time.time,
        post: HttpPost | None = None,
        resolve: Resolver = _resolve,
        tokens: PersonSecrets = _PERSONS,
        worker_ref: str = "a2a-push",
    ) -> None:
        self._authority = authority
        self.settings = settings or PushSettings.from_config()
        self._clock = clock
        self._post = post or judged_post(
            "a2a-push",
            float(self.settings.timeout_s),
            self.settings.allowed_private_hosts,
        )
        self._resolve = resolve
        self._tokens = tokens
        self._worker_ref = worker_ref

    # -- registration (R013.1) ------------------------------------------------

    def register_push_target(
        self, task_id: str, target_url: str, token: str = "", config_id: str = ""
    ) -> A2APushTarget:
        """Validate and store one target on the caller's own task.

        ``token`` is the caller's own, for their receiver. It is kept with the new signature
        key as a secret of the caller, and the target holds the handle of both. Only the
        returned target shows the key; a new registration makes a new one.

        A task the caller does not own answers like an absent task
        (``LookupError``). A terminal task is pushed to the new target at once.
        """
        target = _new_target(task_id, target_url, token, config_id)
        validate_push_url(
            target.url,
            allowed_private_hosts=self.settings.allowed_private_hosts,
            resolve=self._resolve,
        )
        kept = {"url": target.url, "token": token, "key": target.signature_key}
        handle = ""
        for _ in range(_CAS_TRIES):
            item = self._authority._authorized_item(task_id, OWN_WORK_SCOPE)
            if item is None:
                break
            owner = str((item.get("metadata") or {}).get("a2a_owner_ref") or "")
            handle = handle or self._tokens.keep(owner, kept)
            if self._stored(
                task_id,
                item,
                {
                    "id": target.config_id,
                    "url": target.url,
                    "token_handle": handle,
                    "has_token": bool(token),
                },
            ):
                return target
        if handle:
            self._forget({"owner_ref": owner}, handle)
        if item is None:
            raise LookupError("task not found")
        raise PushRefused("PUSH_URL_INVALID")

    def _stored(
        self, task_id: str, item: Mapping[str, Any], entry: Mapping[str, Any]
    ) -> bool:
        """Put the target on the task; False when it is full or somebody else was first."""
        metadata = dict(item.get("metadata") or {})
        held = list(metadata.get(TARGETS_KEY, ()))
        others = [target for target in held if not _same_target(target, entry)]
        if len(others) >= MAX_TARGETS:
            return False
        metadata[TARGETS_KEY] = [*others, dict(entry)]
        engine = self._authority.work_engine()
        if not work_items.cas_work_item_metadata(engine, item, metadata=metadata):
            return False
        if item.get("status") in work_items.TERMINAL_WORK_ITEM_STATUSES:
            # A notification that already waits still needs its own key.
            self.enqueue(task_id, item, targets=[entry])
        else:
            self._forget_replaced(metadata.get("a2a_owner_ref"), held, entry)
        return True

    def _forget_replaced(
        self, owner: Any, held: Iterable[Mapping[str, Any]], entry: Mapping[str, Any]
    ) -> None:
        """Nothing was sent with the key of the registration that this one replaces."""
        for target in held:
            if _same_target(target, entry) and target.get("token_handle"):
                self._forget({"owner_ref": owner}, str(target["token_handle"]))

    def push_targets(self, task_id: str) -> list[A2APushTarget]:
        """The targets of the caller's task; an unknown task is a ``LookupError``."""
        item = self._authority._authorized_item(task_id, "kg:read")
        if item is None:
            raise LookupError("task not found")
        return [
            A2APushTarget(
                task_id=task_id,
                config_id=_id_of(target),
                url=str(target["url"]),
                has_token=bool(target.get("has_token")),
            )
            for target in (item.get("metadata") or {}).get(TARGETS_KEY, ())
        ]

    def remove_push_target(self, task_id: str, config_id: str) -> None:
        """Take one target from the caller's task and forget its secret."""
        for _ in range(_CAS_TRIES):
            if self._removed(task_id, config_id):
                return
        raise A2AStillChanging()

    def _removed(self, task_id: str, config_id: str) -> bool:
        """Take the target away; False when the task changed under it."""
        item = self._authority._authorized_item(task_id, OWN_WORK_SCOPE) or {}
        metadata = dict(item.get("metadata") or {})
        held = list(metadata.get(TARGETS_KEY, ()))
        gone = [target for target in held if _id_of(target) == config_id]
        if not gone:
            raise LookupError("no such notification")
        metadata[TARGETS_KEY] = [target for target in held if target not in gone]
        engine = self._authority.work_engine()
        if not work_items.cas_work_item_metadata(engine, item, metadata=metadata):
            return False
        self._forget_ended(item, metadata.get("a2a_owner_ref"), gone)
        return True

    def _forget_ended(
        self, item: Mapping[str, Any], owner: Any, gone: Iterable[Mapping[str, Any]]
    ) -> None:
        """A notification that already waits still needs its key and forgets it itself."""
        if item.get("status") in work_items.TERMINAL_WORK_ITEM_STATUSES:
            return
        for target in gone:
            if target.get("token_handle"):
                self._forget({"owner_ref": owner}, str(target["token_handle"]))

    # -- enqueue (R013.2) -----------------------------------------------------

    def enqueue(
        self,
        task_id: str,
        item: Mapping[str, Any],
        *,
        targets: Iterable[Mapping[str, Any]] | None = None,
    ) -> int:
        """Submit one ``a2a_push`` WorkItem per target of a terminal task."""
        metadata = item.get("metadata") or {}
        wanted = list(targets if targets is not None else metadata.get(TARGETS_KEY, ()))
        if not wanted:
            return 0
        task = self._authority.project_held(dict(item), task_id=task_id)
        document = task.document()
        state = str(document.get("status", {}).get("state", ""))
        engine = self._authority.work_engine()
        for target in wanted:
            key = _item_key(item.get("work_item_id"), state, target)
            work_items.submit_work_item_atomic(
                engine,
                kind=PUSH_KIND,
                idempotency_key=f"a2a-push:{key}",
                max_attempts=self.settings.max_attempts,
                description="a2a push notification",
                metadata={
                    "task_id": task_id,
                    "state": state,
                    "url": target["url"],
                    "owner_ref": metadata.get("a2a_owner_ref"),
                    **_token_fields(target),
                    "task": document,
                },
            )
        return len(wanted)

    # -- delivery (R013.2) ----------------------------------------------------

    def _backoff_s(self, failures: int) -> float:
        base, cap = self.settings.backoff_base_s, self.settings.backoff_cap_s
        return float(min(base * 2**failures, cap))

    async def _judged(self, item: Mapping[str, Any], claim: Mapping[str, Any]) -> str:
        """Attempt an item, or end one that names a secret of the installation."""
        metadata = item.get("metadata") or {}
        if not metadata.get("token_ref"):
            return await self._attempt(item, claim)
        item_id = str(item["work_item_id"])
        logger.warning("a2a push %s refused: %s", item_id, TOKEN_REFERENCE)
        return await self._ended(item_id, metadata, claim, TOKEN_REFERENCE)

    async def _attempt(self, item: Mapping[str, Any], claim: Mapping[str, Any]) -> str:
        """One delivery attempt of a claimed item; returns its outcome."""
        engine = self._authority.work_engine()
        item_id = str(item["work_item_id"])
        metadata = item.get("metadata") or {}
        url = str(metadata.get("url", ""))
        try:
            host = validate_push_url(
                url,
                allowed_private_hosts=self.settings.allowed_private_hosts,
                resolve=self._resolve,
            )
            ok = await asyncio.to_thread(self._send, item_id, metadata, url)
        except Exception:
            logging.getLogger(__name__).debug(
                "a failed delivery is retried, never raised", exc_info=True
            )
            host, ok = urlsplit(url).hostname or "", False
        if ok:
            return await self._ended(item_id, metadata, claim)
        attempt = int(claim.get("attempt") or 1)
        if attempt >= self.settings.max_attempts:
            logger.warning("a2a push dead letter for host %s", host)
            return await self._ended(item_id, metadata, claim, DEAD_LETTER)
        await asyncio.to_thread(
            work_items.defer_work_item,
            engine,
            item_id,
            claim,
            next_retry_at=self._clock() + self._backoff_s(attempt - 1),
            reason_ref="PUSH_DELIVERY_FAILED",
            now=self._clock(),
        )
        return "deferred"

    async def _ended(
        self,
        item_id: str,
        metadata: Mapping[str, Any],
        claim: Mapping[str, Any],
        error: str = "",
    ) -> str:
        """Commit the end of an item, and forget the token that nobody needs any more."""
        said = {"outcome": "failed", "error_ref": error} if error else _SUCCEEDED
        result = await asyncio.to_thread(
            work_items.commit_result,
            self._authority.work_engine(),
            item_id,
            claim,
            **said,
        )
        handle = str(metadata.get("token_handle") or "")
        if handle and result is work_items.CommitResult.COMMITTED:
            await asyncio.to_thread(self._forget, metadata, handle)
        return result

    def _forget(self, metadata: Mapping[str, Any], handle: str) -> None:
        try:
            self._tokens.drop(str(metadata.get("owner_ref") or ""), handle)
        except Exception as exc:  # the notification has ended all the same
            logger.warning("a token stays kept (%s)", type(exc).__name__, exc_info=True)

    def _kept(self, metadata: Mapping[str, Any], url: str) -> dict[str, Any]:
        """The key and the token kept for exactly this receiver, or ``LookupError``."""
        owner = str(metadata.get("owner_ref") or "")
        kept = self._tokens.read(owner, str(metadata.get("token_handle") or ""))
        if kept.get("url") != url or not kept.get("key"):
            raise LookupError("no key is kept for this receiver")
        return kept

    def _send(self, item_id: str, metadata: Mapping[str, Any], url: str) -> bool:
        kept = self._kept(metadata, url)
        stamp = str(int(self._clock()))
        document = dict(metadata.get("task") or {})
        headers = {
            "Content-Type": "application/json",
            "X-Arbora-Delivery": item_id,
            "X-Arbora-Timestamp": stamp,
            "X-Arbora-Signature": sign_payload(
                str(kept["key"]), stamp, canonical_body(document)
            ),
        }
        if kept.get("token"):
            headers["Authorization"] = f"Bearer {kept['token']}"
        return 200 <= self._post("POST", url, document, headers) < 300

    async def run_once(self, sessions: Iterable[Any]) -> list[tuple[str, str]]:
        """Claim and attempt every due push item of each tenant session."""
        outcomes: list[tuple[str, str]] = []
        engine = self._authority.work_engine()
        for session in sessions:
            with use_session(session):
                async for item in self._open(PUSH_KIND):
                    claim = await asyncio.to_thread(
                        work_items.claim_specific,
                        engine,
                        str(item["work_item_id"]),
                        token=self._worker_ref,
                        lease_ttl_s=_LEASE_S,
                        now=self._clock(),
                    )
                    if claim is None:
                        continue
                    outcome = await self._judged(item, claim)
                    outcomes.append((str(item["work_item_id"]), outcome))
        return outcomes

    async def _open(self, kind: str) -> AsyncIterator[Mapping[str, Any]]:
        """The items of one kind that have not ended, page by page."""
        cursor: str | None = None
        while True:
            page = await asyncio.to_thread(
                work_items.list_work_items,
                self._authority.work_engine(),
                kind=kind,
                cursor=cursor,
                limit=_PAGE,
            )
            for item in page.get("items", ()):
                if item.get("status") not in work_items.TERMINAL_WORK_ITEM_STATUSES:
                    yield item
            cursor = page.get("next_cursor")
            if not cursor:
                return

    async def count_references(self, session: Any) -> int:
        """How many stored targets name a secret of the installation; none is resolved."""
        with use_session(session):
            waiting = [i.get("metadata") or {} async for i in self._open(PUSH_KIND)]
            tasks = [i.get("metadata") or {} async for i in self._open(_TASK_KIND)]
        targets = [t for task in tasks for t in task.get(TARGETS_KEY, ())]
        return sum(1 for held in (*waiting, *targets) if held.get("token_ref"))


def _new_target(
    task_id: str, target_url: str, token: str, config_id: str
) -> A2APushTarget:
    """A target with a new signature key; without an id of the caller it gets its own."""
    try:
        return A2APushTarget(
            task_id=task_id,
            config_id=config_id or _config_id(target_url),
            url=target_url,
            has_token=bool(token),
            signature_key=secrets.token_urlsafe(32),
        )
    except ValueError:
        raise PushRefused("PUSH_URL_INVALID") from None


class PushDeliveryService:
    """The host background service: poll the engine's push items until stopped."""

    def __init__(
        self,
        worker: PushDeliveryWorker,
        process_session: Callable[[], Any],
        *,
        sleep: Callable[[float], Any] = asyncio.sleep,
        poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
        emit: Callable[[str, Mapping[str, Any]], None] | None = None,
    ) -> None:
        self.worker = worker
        self._session = process_session
        self._sleep = sleep
        self._poll = poll_interval_s
        self._emit = emit or (lambda _event, _fields: None)
        self._told = False

    async def _tell_references(self) -> bool:
        """Say once how many old targets will end as refused; False asks again later."""
        if self._told:
            return True
        try:
            count = await self.worker.count_references(self._session())
        except Exception:
            logger.debug("the stored targets are counted later", exc_info=True)
            return False
        if count:
            self._emit("a2a_push_references_refused", {"targets": count})
        return True

    async def run(self, should_stop: Callable[[], bool]) -> None:
        while not should_stop():
            self._told = await self._tell_references()
            try:
                await self.worker.run_once((self._session(),))
            except Exception:
                logging.getLogger(__name__).debug(
                    "the next poll retries", exc_info=True
                )
                self._emit("a2a_push_poll_failed", {})
            await self._sleep(self._poll)
