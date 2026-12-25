"""Memory webhook subscriptions (ARBORA-MESSAGING-R700.1).

A subscription is ``{subscription_id, tenant, url, key_handle, topics, active}``. Arbora
makes a random signature key for each registration, like for the notifications of runs
(ARBORA-A2A-R013.6). The answer shows it once; the entry holds only its handle. An entry
from before has no handle: it is refused, and nothing is sent for it. Entries persist in the engine KV namespace ``webhook_subscriptions`` under
``<tenant>/<subscription_id>``; ``send`` is the engine call of the caller
(``KvPut``, ``KvCas``, ``KvGet``, ``KvScan``, ``KvDelete``), so arbora holds no
store of its own.
"""

from __future__ import annotations

import asyncio
import builtins
import json
import logging
import secrets
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any
from urllib.parse import urlsplit

from arbora.security.person_secrets import PersonSecrets

logger = logging.getLogger(__name__)

NAMESPACE = "webhook_subscriptions"
TOPICS = ("memory.derivation.completed", "memory.claim.changed", "memory.card.updated")

_KEYS = PersonSecrets()

#: ``send(method, params, idempotency_key)`` returns the engine payload.
EngineSend = Callable[[str, dict[str, Any], str | None], Awaitable[Any]]


class InvalidSubscription(ValueError):
    """The request is invalid; ``field`` names the offending field and ``code`` why."""

    def __init__(self, field: str, code: str = "INVALID_ARGUMENT") -> None:
        self.field = field
        self.code = code
        super().__init__(field)


def _payload(result: Any) -> Any:
    return getattr(result, "payload", result)


def _encode(value: Mapping[str, Any]) -> bytes:
    return json.dumps(dict(value), sort_keys=True, separators=(",", ":")).encode()


def _decode(raw: Any) -> dict[str, Any]:
    if isinstance(raw, (bytes, bytearray, memoryview)):
        try:
            value = json.loads(bytes(raw))
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}
    return raw if isinstance(raw, dict) else {}


def _owner(tenant: str) -> str:
    """Whose secrets the keys of a tenant's subscriptions are."""
    return f"memory-webhooks:{tenant}"


def shown(record: Mapping[str, Any]) -> dict[str, Any]:
    """An entry for its administrator; ``register_again`` says that nothing is sent."""
    told = {k: v for k, v in record.items() if k not in {"key_handle", "secret_ref"}}
    return {**told, "register_again": not record.get("key_handle")}


def shown_all(records: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What the operator sees of these subscriptions."""
    return [shown(record) for record in records]


def validate(*, subscription_id: str, url: str, topics: list[str]) -> None:
    """Raise ``InvalidSubscription`` naming the first invalid field."""
    if not subscription_id or "/" in subscription_id:
        raise InvalidSubscription("subscription_id")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.netloc:
        raise InvalidSubscription("url")
    if not topics or any(topic not in TOPICS for topic in topics):
        raise InvalidSubscription("topics")


class SubscriptionStore:
    """The tenant's subscriptions over the engine KV namespace."""

    def __init__(self, send: EngineSend, keys: PersonSecrets = _KEYS) -> None:
        self._send = send
        self._keys = keys
        self._has_told = False

    @staticmethod
    def _key(tenant: str, subscription_id: str) -> str:
        return f"{tenant}/{subscription_id}"

    async def subscribe(
        self,
        tenant: str,
        *,
        subscription_id: str,
        url: str,
        topics: list[str],
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Register or replace one subscription; ``signature_key`` is shown only here."""
        validate(subscription_id=subscription_id, url=url, topics=topics)
        made = secrets.token_urlsafe(32)
        record = {
            "subscription_id": subscription_id,
            "tenant": tenant,
            "url": url,
            "key_handle": await asyncio.to_thread(
                self._keys.keep, _owner(tenant), {"url": url, "key": made}
            ),
            "topics": sorted(set(topics)),
            "active": True,
        }
        before, version = await self._held(tenant, subscription_id)
        # Compare-and-set on the version read, so a concurrent writer is refused.
        receipt = _payload(
            await self._send(
                "KvCas",
                {
                    "namespace": NAMESPACE,
                    "key": self._key(tenant, subscription_id),
                    "expected_version": version,
                    "new": _encode(record),
                },
                idempotency_key,
            )
        )
        if not receipt.get("swapped"):
            await self._forget(tenant, record)
            raise InvalidSubscription("subscription_id", "WRITE_CONFLICT")
        await self._forget(tenant, before)
        return {**shown(record), "signature_key": made}

    async def _held(
        self, tenant: str, subscription_id: str
    ) -> tuple[dict[str, Any], int]:
        """The entry and its version; an empty one with version 0 when there is none."""
        request = {"namespace": NAMESPACE, "key": self._key(tenant, subscription_id)}
        current = _payload(await self._send("KvGet", request, None))
        if not isinstance(current, Mapping) or "value" not in current:
            return {}, 0
        return _decode(current["value"]), int(current.get("version", 0))

    async def _forget(self, tenant: str, record: Mapping[str, Any]) -> None:
        """Drop the key of an entry that does not count any more."""
        handle = str(record.get("key_handle") or "")
        if not handle:
            return
        try:
            await asyncio.to_thread(self._keys.drop, _owner(tenant), handle)
        except Exception:  # the entry is changed all the same
            logger.warning("a signature key stays kept", exc_info=True)

    async def signature_key(self, record: Mapping[str, Any]) -> str:
        """The key of an entry for exactly its address, or ``""`` when there is none."""
        handle = str(record.get("key_handle") or "")
        if not handle:
            return ""
        owner = _owner(str(record["tenant"]))
        kept = await asyncio.to_thread(self._keys.read, owner, handle)
        return str(kept["key"]) if kept.get("url") == record["url"] else ""

    async def tell_refused(self) -> None:
        """Say once how many entries name a secret of before; nothing is sent for them."""
        if self._has_told:
            return
        refused = [r for r in await self._scan("") if not r.get("key_handle")]
        self._has_told = True
        if refused:
            logger.warning(
                "%d memory webhooks are refused, because they name a stored secret. "
                "Register each again with webhook.memory.subscribe and give the "
                "receiver the signature_key of the answer",
                len(refused),
            )

    async def unsubscribe(
        self, tenant: str, subscription_id: str, *, idempotency_key: str | None = None
    ) -> bool:
        before, _version = await self._held(tenant, subscription_id)
        result = await self._send(
            "KvDelete",
            {"namespace": NAMESPACE, "key": self._key(tenant, subscription_id)},
            idempotency_key,
        )
        await self._forget(tenant, before)
        return bool(_payload(result))

    async def list(self, tenant: str) -> list[dict[str, Any]]:
        """Every subscription of ``tenant``; another tenant's are never read."""
        entries = await self._scan(f"{tenant}/")
        return [record for record in entries if record.get("tenant") == tenant]

    async def _scan(self, prefix: str) -> builtins.list[dict[str, Any]]:
        records: builtins.list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            request: dict[str, Any] = {
                "namespace": NAMESPACE,
                "prefix": prefix,
                "limit": 200,
            }
            if cursor:
                request["cursor"] = cursor
            page = _payload(await self._send("KvScan", request, None))
            rows = page.get("entries", []) if isinstance(page, Mapping) else []
            for row in rows:
                if isinstance(row, Mapping):
                    records.append(_decode(row.get("value")))
            cursor = page.get("next_cursor") if isinstance(page, Mapping) else None
            if not cursor:
                return records

    async def active_for(
        self, tenant: str, topic: str
    ) -> builtins.list[dict[str, Any]]:
        """Active subscriptions of ``tenant`` that listen to ``topic``."""
        return [
            record
            for record in await self.list(tenant)
            if record.get("active") and topic in record.get("topics", ())
        ]
