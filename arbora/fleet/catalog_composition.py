"""Bind the existing EG reader and multiplexer cache to fleet operations."""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from collections.abc import (
    Awaitable,
    Callable,
    Iterable,
    Mapping,
    MutableMapping,
    Sequence,
)
from functools import partial
from types import SimpleNamespace
from typing import Any, Protocol, cast

from arbora.api.domain.fleet.ranking import FLOOR_ONLY
from arbora.fleet.admitted_lists import with_admitted_lists
from arbora.fleet.catalog_items import CatalogItem, FleetCatalog
from arbora.fleet.catalog_sources import CombinedFleetSource, SdkRead, tools_told_to_one
from arbora.fleet.configured_fleet import learn_registration
from arbora.fleet.engine_standing import EngineStanding, Part, Standing
from arbora.fleet.evidence_first import wait_for_proofs
from arbora.fleet.multiplexer_ops import (
    CoverageEndpoints,
    CoverageRegistry,
    Invoke,
    Loadable,
    Mount,
    MultiplexerOps,
    NativeName,
    Notify,
    ReadItem,
    SessionKeyFor,
    UnadmittedServers,
)
from arbora.fleet.not_ready import note_answer
from arbora.fleet.person_questions import SIGN_IN, Told
from arbora.fleet.pin_store import PinStore
from arbora.fleet.release_proof import (
    forget_answer,
    has_pack,
    has_told_its_lists,
    is_replaced,
    known_facts,
)
from arbora.fleet.server_class import policy_for
from arbora.fleet.server_report import serving_names
from arbora.fleet.session_loads import SessionLoads

logger = logging.getLogger(__name__)


#: The engine's catalog before its first read.
_NOTHING_READ = SimpleNamespace(servers=(), unread=True)


async def _first_catalog(reader: VerifiedReader) -> Any:
    """What the first read brought, or nothing while it still runs."""
    return await reader.kept() or _NOTHING_READ


class VerifiedReader(Protocol):
    async def read(self, *, fresh: bool = False) -> Any: ...

    async def advance(self, *, again: bool = False, doubt: bool = False) -> bool: ...

    async def kept(self) -> Any: ...

    async def standing(self, server: str, part: Part, /) -> Standing: ...


class CachedProbe(Protocol):
    _probe_cache: MutableMapping[str, Mapping[str, Any]]

    def status_snapshot(self) -> Mapping[str, Any]: ...


#: The engine's code in the text of a rejected import or a refused step.
_REJECTED = re.compile(r"(?:was rejected:|\brefused) ([A-Z][A-Z0-9_]+)\b")
_EXCEPTION = re.compile(
    r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Refused|Failed))\b"
)


def rejection_codes(failed: Mapping[str, Any]) -> dict[str, str]:
    """Each failed server's pack rejection code, exactly as the engine gave it.

    A failure without an engine code reports its exception type, so the reason
    is never hidden (ARBORA-FLEET-R096)."""
    codes: dict[str, str] = {}
    for name, text in failed.items():
        message = str(text)
        found = _REJECTED.search(message) or _EXCEPTION.match(message)
        codes[str(name)] = found.group(1) if found else "UNKNOWN"
    return codes


async def _cached_protocol(mux: CachedProbe) -> Mapping[str, Mapping[str, Any]]:
    """Use completed probes of registered servers only; never start a sweep here.

    The registry is the operation authority: a cached probe of a server the
    registry does not hold is never served.
    """
    # A server an operator registered at run time has no started child yet; its
    # probe is served all the same (ARBORA-FLEET-R101.10).
    registered = {*mux.status_snapshot().get("children", {}), *serving_names()}
    # A copy: the thread that merges the catalog drops the answers of a changed server.
    held = with_admitted_lists(dict(mux._probe_cache))
    return dict(filter(lambda entry: entry[0] in registered, held.items()))


#: A server whose probe failed or is never cached (an OAuth-gated child) is
#: not re-probed before this many seconds. A cached probe that is later
#: invalidated is re-probed on the next request. An explicit refresh of one
#: server runs at most once per window too.
PRIME_RETRY_S = 60.0
#: One server's priming probe may take at most this long.
PRIME_TIMEOUT_S = 20.0


def _good(info: Mapping[str, Any] | None) -> bool:
    return isinstance(info, Mapping) and info.get("error") is None


def _record_of(server: str) -> int | None:
    """The revision of the record under which a server is asked now."""
    registration = policy_for(server).registration
    return None if registration is None else registration.revision


def _still_counts(server: str, info: Mapping[str, Any] | None) -> bool:
    """Whether an earlier answer is good, and of the release that is served now."""
    return info is not None and _good(info) and not is_replaced(server, info)


def _summary(info: Mapping[str, Any] | None) -> dict[str, Any]:
    """The caller-visible outcome of one refresh: a count, never the tools."""
    if not isinstance(info, Mapping):
        return {"tools": 0, "error": "refresh failed"}
    return {
        "tools": int(info.get("tool_count", len(info.get("tools") or ()))),
        "error": info.get("error"),
        "probed_at": info.get("probed_at"),
    }


def _account_missing(told: Told) -> dict[str, Any]:
    """The code and the sentence for the person whose account the server wants."""
    if told.sign_in is None:
        return {}
    code, sentence = told.sign_in
    return {"error": sentence, SIGN_IN: code}


def _asks_as_the_person(mux: Any, server: str) -> bool:
    asks = getattr(getattr(mux, "probe", None), "asks_as_the_person", None)
    return asks is not None and asks(server)


#: When a server was asked, and the revision of its record at that time.
_Asked = tuple[float, int | None]
_NEVER: _Asked = (-math.inf, None)


class ProbePrimer:
    """Keep the probed half of the fleet catalog current.

    The verified EG catalog carries no input schema or tool annotations; the
    live probe does. Calling the primer probes only the servers a request
    names, so the served path never sweeps the fleet. A probe past the
    multiplexer's TTL is served while one background re-probe runs
    (ARBORA-FLEET-R070), and :meth:`refresh` re-reads a server at once, for a
    ``fleet.call`` of a tool the catalog does not know yet (ARBORA-FLEET-R071)
    and for the explicit refresh operation. A failed re-probe is logged and
    leaves the last good probe in place.
    """

    def __init__(
        self,
        mux: Any,
        *,
        retry_s: float = PRIME_RETRY_S,
        timeout_s: float = PRIME_TIMEOUT_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._mux = mux
        self._probe = getattr(mux, "probe_server", None)
        self._retry_s = retry_s
        self._timeout_s = timeout_s
        self._clock = clock
        self._attempted: dict[str, _Asked] = {}
        self._refreshed: dict[str, _Asked] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._background: dict[str, asyncio.Task[Any]] = {}

    def _throttled(self, stamps: Mapping[str, _Asked], server: str) -> bool:
        """Whether the server was asked just now, under the record that it has now.

        A person who approves its address or its tools changes the record. What it
        answered before says nothing about it then (ARBORA-FLEET-R101.10).
        """
        last_s, record = stamps.get(server, _NEVER)
        recent = self._clock() - last_s < self._retry_s
        return recent and record == _record_of(server)

    def _asked_now(self, server: str) -> _Asked:
        return self._clock(), _record_of(server)

    def _fresh(self, server: str) -> bool:
        if not _good(self._mux._probe_cache.get(server)):
            return False
        fresh = getattr(getattr(self._mux, "probe", None), "kept_fresh", None)
        return fresh is None or fresh(server) is not None

    def _asks_as_the_person(self, server: str) -> bool:
        return _asks_as_the_person(self._mux, server)

    def _may_refresh_later(self, server: str) -> bool:
        """Whether an older answer serves while a task without the person asks again.

        Nothing is asked in the name of a person after their request has ended.
        """
        told = has_told_its_lists(self._mux._probe_cache.get(server))
        return told and not self._asks_as_the_person(server)

    def _keep_last_good(self, server: str, previous: Any) -> None:
        if _still_counts(server, previous) and not _good(
            self._mux._probe_cache.get(server)
        ):
            logger.warning("fleet re-probe of %s failed; keeping its catalog", server)
            self._mux._probe_cache[server] = previous

    def _answered_well(self, server: str, info: Any) -> bool:
        """Whether this answer was good; a kept good record alone does not count."""
        return _good(info) and _good(self._mux._probe_cache.get(server))

    async def _probe_once(self, server: str, *, force: bool) -> Any:
        """Probe one server; a good cached result clears its retry window."""
        probe = cast(Callable[..., Awaitable[Any]], self._probe)
        previous = self._mux._probe_cache.get(server)
        self._attempted[server] = self._asked_now(server)
        run = probe(server, force=True) if force else probe(server)
        try:
            info = await asyncio.wait_for(run, timeout=self._timeout_s)
        except Exception as exc:  # priming is best-effort
            logger.warning(
                "fleet probe of %s for catalog schema failed: %s",
                server,
                type(exc).__name__,
                exc_info=True,
            )
            note_answer(server, {"error": "no answer in time"})
            info = None
        self._keep_last_good(server, previous)
        if self._answered_well(server, info):
            # The window throttles failed and never-cached probes only.
            # A cached probe that a later schema refresh drops must be
            # re-primed on the next request, or its tools lose their
            # annotations and a read-only tool resolves as a write.
            self._attempted.pop(server, None)
        return info

    def _lock(self, server: str) -> asyncio.Lock:
        return self._locks.setdefault(server, asyncio.Lock())

    async def _reprobe_stale(self, server: str) -> None:
        async with self._lock(server):
            if not self._fresh(server):
                await self._probe_once(server, force=False)

    def _refresh_in_background(self, server: str) -> None:
        task = self._background.get(server)
        if (task is not None and not task.done()) or self._throttled(
            self._attempted, server
        ):
            return
        self._background[server] = asyncio.ensure_future(self._reprobe_stale(server))

    async def __call__(self, servers: Iterable[str]) -> None:
        """Probe what is not known, all at once: a slow server costs its own time only."""
        unknown = list(filter(self._must_wait, _named(servers)))
        if self._probe is not None and unknown:
            await asyncio.gather(*map(self._prime_one, unknown))

    def _must_wait(self, server: str) -> bool:
        """Whether nothing can be served yet; an older answer is, and is asked again."""
        if self._probe is None or self._fresh(server):
            return False
        older = self._may_refresh_later(server)
        if older:
            self._refresh_in_background(server)
        return not older

    async def _prime_one(self, server: str) -> None:
        if self._asks_as_the_person(server):
            await self._mux.probe.outcome_for_the_caller(server)
            return
        async with self._lock(server):
            if self._fresh(server) or self._throttled(self._attempted, server):
                return
            await self._probe_once(server, force=False)

    async def _refreshed_now(self, server: str) -> Any:
        """The new answer; within the retry window the kept one."""
        if self._throttled(self._refreshed, server):
            return self._mux._probe_cache.get(server)
        self._refreshed[server] = self._asked_now(server)
        info = await self._probe_once(server, force=True)
        return self._mux._probe_cache.get(server, info)

    async def refresh(self, servers: Iterable[str]) -> dict[str, dict[str, Any]]:
        """Re-probe each named server now, at most once per retry window."""
        if self._probe is None:
            return {}
        named = _named(servers)
        told = await asyncio.gather(*map(self._refresh_one, named))
        return dict(zip(named, told, strict=True))

    async def _refresh_one(self, server: str) -> dict[str, Any]:
        if self._asks_as_the_person(server):
            # The window counts for this person and this connector.
            told = await self._mux.probe.outcome_for_the_caller(server, force=True)
            if told is None:
                return _summary(None)
            row = {"tools": told.tools, "error": told.error, **told.open}
            return row | _account_missing(told)
        async with self._lock(server):
            return _summary(await self._refreshed_now(server))


def _named(servers: Iterable[str]) -> list[str]:
    """The usable names, each one once."""
    return list(dict.fromkeys(s for s in servers if isinstance(s, str) and s))


def own_effects_of(mux: Any) -> dict[str, Any]:
    probe = getattr(mux, "probe", None)
    asks = getattr(probe, "effects_for_the_caller", None)
    if asks is None:
        return {}
    return {"own_effects": asks, "own_items": partial(_own_items, mux)}


async def _own_items(mux: Any, server: str) -> Mapping[str, CatalogItem] | None:
    """What a server without a pack tells the caller alone; it is asked now.

    Nothing of it is kept, and nobody else sees it (ARBORA-FLEET-R021.5). ``None`` for a
    server that tells everybody the same: then the shared catalog counts.
    """
    if not _asks_as_the_person(mux, server) or has_pack(server):
        return None
    return tools_told_to_one(server, await mux.probe.probe_server(server))


def probe_primer(
    mux: Any,
    *,
    retry_s: float = PRIME_RETRY_S,
    timeout_s: float = PRIME_TIMEOUT_S,
    clock: Callable[[], float] = time.monotonic,
) -> ProbePrimer:
    """The primer for one multiplexer; see :class:`ProbePrimer`."""
    return ProbePrimer(mux, retry_s=retry_s, timeout_s=timeout_s, clock=clock)


def _unconfirmed(mux: Any) -> frozenset[str]:
    from arbora.fleet.onboarding_service import unconfirmed_connectors

    return unconfirmed_connectors(mux)


def compose_multiplexer_ops(
    *,
    reader: VerifiedReader,
    mux: CachedProbe,
    sdk_entries: SdkRead,
    visible: Callable[[CatalogItem, Any], Awaitable[bool]],
    loadable: Loadable,
    callable_item: Loadable,
    mount: Mount,
    notify: Notify,
    invoke: Invoke,
    session_key_for: SessionKeyFor,
    native_name: NativeName | None = None,
    read_item: ReadItem | None = None,
    cap: int = 64,
    pinned_cap: int | None = None,
    idle_ttl_seconds: int = 3600,
    pin_store: PinStore | None = None,
    coverage_registry: CoverageRegistry | None = None,
    coverage_endpoints: CoverageEndpoints | None = None,
    unadmitted_servers: UnadmittedServers | None = None,
    tool_ranker: Callable[..., Awaitable[Sequence[str]]] | None = None,
    tool_recorder: Callable[[Any, list[dict[str, str]]], Awaitable[None]] | None = None,
) -> MultiplexerOps:
    """Build one operation service without claiming the MCP cutover is wired.

    ``reader`` is the process's already-bound ``DeferredFleetCatalogReader``.
    ``mux`` is the same process singleton used by the MCP server. The
    discovery/load-authorization policy owns ``visible``/``loadable``, and
    the native MCP tool registration and list-changed notification path owns
    the ``mount``/``notify`` hooks; supplying neither cannot silently widen
    authority. ``pinned_cap`` defaults to the ``FLEET_PINNED_CAP`` setting;
    ``pin_store`` is the durable per-principal pin store (without one the pin
    operations refuse ``UNAVAILABLE``).
    """

    async def live() -> Mapping[str, Mapping[str, Any]]:
        return await _cached_protocol(mux)

    primer = probe_primer(mux)

    async def prime(servers: Iterable[str]) -> None:
        named = _named(servers)
        await wait_for_proofs(named)
        await primer(named)

    def drop_probe(server: str) -> None:
        # ARBORA-FLEET-R040.3: a redeployed connector's cached probe is stale.
        mux._probe_cache.pop(server, None)
        forget_answer(server)

    async def verified() -> Any:
        """The engine's catalog; the last one, or none, while the engine has no answer.

        The live servers are served either way (ARBORA-FLEET-R101.30).
        """
        last = getattr(mux, "_fleet_catalog", None)
        if last is None and getattr(mux, "_catalog", None) is not None:
            return await _first_catalog(reader)
        try:
            return await reader.read()
        except Exception as exc:
            if last is None:
                raise
            logger.warning("the last engine catalog is served: %s", exc, exc_info=True)
            return last

    source = CombinedFleetSource(
        verified=verified,
        live=live,
        sdk=sdk_entries,
        on_redeploy=drop_probe,
        asks_alone=partial(_asks_as_the_person, mux),
    )
    virtual = getattr(getattr(mux, "fleet", None), "virtual_catalog", None)
    catalog = FleetCatalog(
        (source,),
        visible,
        source_approvals=getattr(virtual, "source_approval_report", None),
        ranking=getattr(getattr(mux, "fleet", None), "ranking", FLOOR_ONLY),
    )

    def health() -> Mapping[str, Any]:
        return mux.status_snapshot().get("children", {})

    if pinned_cap is None:
        pinned_cap = cast(Any, mux).fleet.config.fleet_pinned_cap
    if unadmitted_servers is None:

        def unadmitted_servers():
            return list(mux.status_snapshot().get("unadmitted_servers", ()))

    def pack_rejections() -> Mapping[str, str]:
        record = mux.status_snapshot().get("fleet_onboarding") or {}
        return rejection_codes(record.get("failed") or {})

    return MultiplexerOps(
        catalog=catalog,
        standing=EngineStanding(
            reader.standing,
            reader.advance,
            learn_registration,
            known_facts,
        ),
        sessions=SessionLoads(
            cap=cap, pinned_cap=pinned_cap, idle_ttl_seconds=idle_ttl_seconds
        ),
        loadable=loadable,
        callable_item=callable_item,
        mount=mount,
        notify=notify,
        invoke=invoke,
        health=health,
        session_key_for=session_key_for,
        native_name=native_name,
        read_item=read_item,
        prime=prime,
        refresh=primer.refresh,
        pin_store=pin_store,
        coverage_registry=coverage_registry,
        coverage_endpoints=coverage_endpoints,
        unadmitted_servers=unadmitted_servers,
        pack_rejections=pack_rejections,
        served_unadmitted=lambda: source.unadmitted_served,
        catalog_read=lambda: getattr(mux, "_fleet_catalog", mux) is not None,
        unconfirmed=lambda: _unconfirmed(mux),
        probe_for=lambda name: mux._probe_cache.get(name),
        tool_ranker=tool_ranker,
        tool_recorder=tool_recorder,
        **own_effects_of(mux),
    )
