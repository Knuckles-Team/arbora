"""Durable pins: the pin operations of the fleet multiplexer (ARBORA-FLEET-R059).

A pin keeps a loadable item loaded across sessions and restarts. It is never wider
than a load by the same caller, and a store failure pins nothing. These operations
are the pin half of :class:`arbora.fleet.multiplexer_ops.MultiplexerOps`, which
inherits them and supplies the catalog, the session loads and the pin store.
"""

from __future__ import annotations

import builtins
import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from arbora.fleet.catalog_items import CatalogItem, FleetCatalog
from arbora.fleet.multiplexer_guards import (
    item_binding,
    load_cap_refusal,
    require_delegate_scope,
)
from arbora.fleet.pin_store import PinRecord, PinStore, pinned_now_ms
from arbora.fleet.session_loads import LoadCapExceeded, SessionLoads

if TYPE_CHECKING:
    from arbora.fleet.multiplexer_ops import Loadable, Notify

logger = logging.getLogger(__name__)

#: One pin or unpin request names at most this many items (ARBORA-FLEET-R059.4).
_MAX_PINNED_ITEMS = 32


class PinOperations:
    """Pin, unpin, restore and list the durable pins of a caller."""

    catalog: FleetCatalog
    sessions: SessionLoads
    _loadable: Loadable
    _notify: Notify
    _pin_store: PinStore | None

    if TYPE_CHECKING:

        def _session_key(self, caller: Any) -> str: ...

        async def _mount_item_for_load(self, item: CatalogItem) -> None: ...

    async def pin(self, caller: Any, items: Iterable[str]) -> dict[str, Any]:
        """Pin loadable items so they stay loaded across sessions and restarts.

        A pin is never wider than a load by the same caller: every item goes
        through the item scopes and the load policy first. A store failure
        pins nothing and leaves the live session unchanged (R059.6)."""
        from arbora.api.invoke.pipeline import OperationRefused

        ids = list(dict.fromkeys(items))
        if not ids or len(ids) > _MAX_PINNED_ITEMS:
            raise OperationRefused(
                "INVALID_ARGUMENT",
                {"reason": f"pin expects 1..{_MAX_PINNED_ITEMS} item ids"},
            )
        require_delegate_scope(caller)
        key = self._session_key(caller)
        store = self._pin_store
        if store is None:
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "the pin store is unavailable"}
            )
        resolved: builtins.list[CatalogItem] = []
        for item_id in ids:
            item = await self.catalog.get(item_id, caller)
            if item is None:
                # A missing item and a hidden one are the same refusal, so a
                # pin never reveals what exists (R059.6).
                raise OperationRefused(
                    "NOT_FOUND",
                    {"reason": f"{item_id} is not a visible fleet item"},
                )
            try:
                loadable = await self._loadable(item, caller)
            except Exception:
                logger.warning("pin failed", exc_info=True)
                raise OperationRefused(
                    "POLICY_UNAVAILABLE",
                    {"reason": "the load policy is unavailable"},
                ) from None
            if not loadable:
                raise OperationRefused(
                    "POLICY_DENIED",
                    {"reason": f"{item_id} is not loadable for this caller"},
                )
            resolved.append(item)
        pinned_before = self.sessions.pinned_items(key)
        new_pins = [item_id for item_id in ids if item_id not in pinned_before]
        if len(pinned_before) + len(new_pins) > self.sessions.pinned_cap:
            raise OperationRefused(
                "LOAD_CAP_EXCEEDED",
                {"cap": "pinned", "pinned": sorted(pinned_before | set(ids))},
            )
        for item in resolved:
            await self._mount_item_for_load(item)
        loaded_before = self.sessions.loaded(key)
        newly_loaded = [item_id for item_id in ids if item_id not in loaded_before]
        try:
            self.sessions.load(
                key,
                ids,
                bindings={item.id: item_binding(item) for item in resolved},
            )
            self.sessions.pin(key, ids)
        except LoadCapExceeded as exc:
            raise load_cap_refusal(exc) from exc
        except ValueError as exc:
            raise OperationRefused("INVALID_ARGUMENT", {"reason": str(exc)}) from exc
        written: builtins.list[str] = []
        try:
            for item in resolved:
                await store.put(
                    PinRecord(
                        tenant=caller.tenant,
                        principal=caller.principal,
                        item_id=item.id,
                        binding=item_binding(item),
                        pinned_at_ms=pinned_now_ms(),
                    )
                )
                written.append(item.id)
        except Exception:
            logger.warning(
                "pin store write failed; rolling back this request", exc_info=True
            )
            # A store failure pins nothing (R059.6): drop what this request
            # already stored, best effort, so no partial pin set survives.
            for item_id in written:
                if item_id in new_pins:
                    try:
                        await store.delete(caller.tenant, caller.principal, item_id)
                    except Exception:
                        logger.warning("pin store rollback failed", exc_info=True)
            self.sessions.unpin(key, new_pins)
            self.sessions.unload(key, newly_loaded)
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "the pin store is unavailable"}
            ) from None
        changed = bool(new_pins) or bool(newly_loaded)
        sent = await self._notify(key) if changed else True
        self.sessions.notification(key, sent)
        return {
            "pinned": ids,
            "session_total": len(self.sessions.loaded(key)),
            "notification_sent": sent,
        }

    async def unpin(self, caller: Any, items: Iterable[str]) -> dict[str, Any]:
        """Unpin items; an item that is not pinned succeeds under ``not_pinned``."""
        from arbora.api.invoke.pipeline import OperationRefused

        ids = list(dict.fromkeys(items))
        if not ids or len(ids) > _MAX_PINNED_ITEMS:
            raise OperationRefused(
                "INVALID_ARGUMENT",
                {"reason": f"unpin expects 1..{_MAX_PINNED_ITEMS} item ids"},
            )
        require_delegate_scope(caller)
        key = self._session_key(caller)
        store = self._pin_store
        if store is None:
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "the pin store is unavailable"}
            )
        try:
            stored = {
                record.item_id
                for record in await store.list(caller.tenant, caller.principal)
            }
        except Exception:
            logger.warning("unpin failed", exc_info=True)
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "the pin store is unavailable"}
            ) from None
        pinned_before = self.sessions.pinned_items(key) | stored
        for item_id in ids:
            if item_id not in stored:
                continue
            try:
                await store.delete(caller.tenant, caller.principal, item_id)
            except Exception:
                logger.warning("unpin failed", exc_info=True)
                raise OperationRefused(
                    "UNAVAILABLE", {"reason": "the pin store is unavailable"}
                ) from None
        self.sessions.unpin(key, ids)
        unpinned = sorted(set(ids) & pinned_before)
        not_pinned = sorted(set(ids) - pinned_before)
        return {
            "unpinned": unpinned,
            "not_pinned": not_pinned,
            "session_total": len(self.sessions.loaded(key)),
        }

    async def restore_pins(self, caller: Any, key: str) -> dict[str, Any]:
        """Reload this caller's stored pins before invisible grants are revoked.

        Every record is re-checked with the caller's current scopes and policy;
        a failed check suspends the pin without deleting it, and a pin that
        passes but no longer fits the session is suspended the same way. The
        session is only touched by pins that pass (R059.4/R059.5)."""
        store = self._pin_store
        if store is None:
            return {"restored": [], "suspended": [], "store_unavailable": True}
        try:
            records = await store.list(caller.tenant, caller.principal)
        except Exception:
            logger.warning("pin store unavailable; no pins restored", exc_info=True)
            return {"restored": [], "suspended": [], "store_unavailable": True}
        restored: builtins.list[str] = []
        suspended: builtins.list[dict[str, str]] = []
        for record in records:
            item = await self.catalog.get(record.item_id, caller)
            if item is None or item_binding(item) != record.binding:
                suspended.append({"item_id": record.item_id, "code": "NOT_FOUND"})
                continue
            code: str | None
            try:
                loadable = await self._loadable(item, caller)
            except Exception:
                logger.warning("restore_pins failed", exc_info=True)
                loadable = False
                code = "POLICY_UNAVAILABLE"
            else:
                code = None if loadable else "POLICY_DENIED"
            if not loadable:
                assert code is not None
                suspended.append({"item_id": record.item_id, "code": code})
                continue
            if item.id in self.sessions.pinned_items(
                key
            ) and item.id in self.sessions.loaded(key):
                # Already restored in this session: nothing to reload, and no
                # list_changed on every request.
                continue
            try:
                await self._mount_item_for_load(item)
                self.sessions.load(
                    key, [item.id], bindings={item.id: item_binding(item)}
                )
                self.sessions.pin(key, [item.id])
            except LoadCapExceeded:
                suspended.append(
                    {"item_id": record.item_id, "code": "LOAD_CAP_EXCEEDED"}
                )
                continue
            except (PermissionError, RuntimeError):
                # The mount is refused: the pin stays stored and suspended.
                suspended.append({"item_id": record.item_id, "code": "UNAVAILABLE"})
                continue
            restored.append(item.id)
        if restored:
            self.sessions.notification(key, await self._notify(key))
        return {"restored": restored, "suspended": suspended}

    async def pins_list(
        self,
        caller: Any,
        *,
        principal: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """The admin view: every pin in the caller's tenant, with suspended state.

        The suspended state is read from the owning principal's own session
        key; the admin never impersonates it (R059.8)."""
        from arbora.api.invoke.pipeline import OperationRefused

        if not 1 <= limit <= 100:
            raise ValueError("limit must be in 1..100")
        store = self._pin_store
        if store is None:
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "the pin store is unavailable"}
            )
        try:
            records, next_cursor = await store.list_tenant(caller.tenant, cursor, limit)
        except Exception:
            logger.warning("pins_list failed", exc_info=True)
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "the pin store is unavailable"}
            ) from None
        rows: builtins.list[dict[str, Any]] = []
        for record in records:
            if principal is not None and record.principal != principal:
                continue
            owner_key = f"{caller.tenant}:{record.principal}"
            rows.append(
                {
                    "principal": record.principal,
                    "item_id": record.item_id,
                    "binding": list(record.binding),
                    "pinned_at_ms": record.pinned_at_ms,
                    "suspended": record.item_id not in self.sessions.loaded(owner_key),
                }
            )
        return {"items": rows, "next_cursor": next_cursor}
