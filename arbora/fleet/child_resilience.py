"""Per-child resilience runtime for the MCP multiplexer.

CONCEPT:MERISTEM-ECO.mcp.profile-differences-from-client — Fleet-Scale MCP Multiplexer Hardening.

The multiplexer aggregates ~50 child MCP servers behind one endpoint. Before
this module, every child was a single shared ``ClientSession`` with no
concurrency control: one slow or wedged child head-of-line blocked every
caller, and a crashed child hard-failed all of its tools until the whole
multiplexer was restarted.

:class:`ChildRuntime` wraps each child with the per-server hardening layer:

* **Bounded concurrency** — an ``asyncio.Semaphore`` caps in-flight calls per
  child (``MCP_CHILD_MAX_CONCURRENCY``, per-server ``max_concurrency``
  override in the server's AgentComponent configuration). Excess calls queue for at most
  ``MCP_CHILD_QUEUE_TIMEOUT`` seconds, then fail with the typed
  :class:`MCPChildBusyError` instead of hanging.
* **Session pools** — remote children may hold N round-robin connections
  (``MCP_CHILD_POOL_SIZE`` / per-server ``pool_size``); stdio children are
  single-pipe and keep exactly one session.
* **Cancellation-safe dispatch** — the child-side call runs in its own
  shielded task; a caller timeout/cancel detaches cleanly without corrupting
  the shared session's request/response bookkeeping.
* **Restart-on-crash** — each connection generation is owned by a supervisor
  task; transport failures tear the generation down and reconnect with
  exponential backoff (cap + jitter). More than ``MCP_CHILD_MAX_RESTARTS``
  restarts inside ``MCP_CHILD_RESTART_WINDOW`` parks the child as ``failed``.
  Calls to a restarting child wait briefly for recovery, then fail with the
  typed :class:`MCPChildUnavailableError` naming the child and its state.
* **Circuit breaker** — consecutive transport failures/timeouts open a
  per-child breaker (``MCP_CHILD_BREAKER_THRESHOLD`` /
  ``MCP_CHILD_BREAKER_COOLDOWN``), short-circuiting calls with the typed
  :class:`MCPChildCircuitOpenError` until a half-open probe succeeds. The
  Arbora-owned per-child state machine with a per-child state gauge.

Crash detection is call-path driven: a stdio process exit or HTTP transport
failure surfaces as a stream/connection error on the next forwarded call,
which triggers the restart cycle (no idle polling of ~50 children).

Metrics land on the OS-5.23 registry (``observability.gateway_metrics``) and
degrade to no-ops when ``prometheus_client`` (the optional ``metrics`` extra)
is absent — the multiplexer runs standalone, so this stays import-light:
``arbora_mcp_child_calls_total{server,outcome}``,
``..._mcp_child_breaker_state{server}``, ``..._mcp_child_restarts_total{server}``,
``..._mcp_child_queue_depth{server}``.

Tenant note: all callers still share each child's credentials (the child
process owns ONE identity). Per-caller credential injection is a deployment
follow-up, not handled here.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import math
import random
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from types import MappingProxyType
from typing import Any

import anyio

from arbora.api.domain.fleet.plan_confirmation import PlanConfirmations
from arbora.core.settings import RuntimeConfig
from arbora.fleet.child_machines import (
    BREAKER_INITIAL,
    CHILD_INITIAL,
    BreakerEvent,
    BreakerState,
    ChildEvent,
    ChildState,
    breaker_transition,
    child_transition,
)
from arbora.fleet.protocol_compat import mcp_protocol_error
from arbora.observability.gateway_metrics import (
    MCP_CHILD_BREAKER_STATE,
    MCP_CHILD_CALLS,
    MCP_CHILD_QUEUE_DEPTH,
    MCP_CHILD_RESTARTS,
)
from arbora.security.log_redaction import redact_for_log

# MCP protocol error (e.g. a terminated streamable-http session). SDK v2
# (>=2.0.0, the floor `fastmcp>=4.0.0b1` pulls in) renamed `McpError` ->
# `MCPError`, but SDK v1 installs (fastmcp 3.x — still what the baked runtime
# images ship) only have the old spelling. A hard
# `from mcp.shared.exceptions import MCPError` therefore raises ImportError at
# MODULE scope on SDK v1, and because `multiplexer.py` imports this module at
# module scope that took the entire arbora fleet loader (meta-tools +
# session-visibility middleware) down with it.
# :func:`mcp_protocol_error` binds whichever spelling the installed SDK exposes
# and raises loudly if neither does; it never falls back to a benign default
# (the older `except ImportError: pass` left the name bound to `()`, which made
# :func:`is_session_dead` return ``False`` for every exception).
MCPError: type[BaseException] = mcp_protocol_error()

logger = logging.getLogger("mcp_multiplexer.child")

_BREAKER_STATE_VALUES = MappingProxyType(
    {BreakerState.CLOSED: 0.0, BreakerState.HALF_OPEN: 1.0, BreakerState.OPEN: 2.0}
)


class _CircuitBreaker:
    """Thread-safe closed/open/half-open breaker for one child transport."""

    error_cls: type[ConnectionError] = ConnectionError
    subject = "MCP child server"

    def __init__(self, endpoint: str, threshold: int, cooldown: float) -> None:
        self.endpoint = endpoint
        self.threshold = int(threshold)
        self.cooldown = float(cooldown)
        self._lock = threading.Lock()
        self._failures = 0
        self._state: BreakerState = BREAKER_INITIAL
        self._opened_at = 0.0
        self._probe_in_flight = False
        self._export_state()

    @property
    def state(self) -> BreakerState:
        return self._state

    @property
    def enabled(self) -> bool:
        return self.threshold > 0

    def _state_value(self) -> float:
        return _BREAKER_STATE_VALUES[self._state]

    def _export_state(self) -> None:
        logger.debug("child breaker state changed: %s", self._state)

    def _fire(self, event: BreakerEvent) -> None:
        """Apply ``event``; the only writer of the breaker state."""
        target = breaker_transition(self._state, event)
        if target == self._state:
            return
        self._state = target
        self._export_state()

    def before_call(self) -> None:
        if not self.enabled:
            return
        with self._lock:
            if self._state is BreakerState.CLOSED:
                return
            if self._state is BreakerState.OPEN:
                remaining = self._opened_at + self.cooldown - time.monotonic()
                if remaining > 0:
                    raise self.error_cls(f"{self.subject} circuit is open")
                self._fire(BreakerEvent.PROBE)
                self._probe_in_flight = True
                return
            if self._probe_in_flight:
                raise self.error_cls(f"{self.subject} probe is already in flight")
            self._probe_in_flight = True

    def record_success(self) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._failures = 0
            self._probe_in_flight = False
            self._fire(BreakerEvent.RECOVER)

    def record_failure(self) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._failures += 1
            was_probe = self._probe_in_flight
            self._probe_in_flight = False
            if was_probe or self._failures >= self.threshold:
                self._opened_at = time.monotonic()
                self._fire(BreakerEvent.TRIP)


# Transport-level failures that indicate a dead child (stdio process exit,
# closed pipe, HTTP connect/reset). Application-level tool errors are NOT in
# this set — a child that answers with an error is alive.
TRANSPORT_EXCEPTIONS: tuple[type[BaseException], ...] = (
    OSError,
    EOFError,
    anyio.BrokenResourceError,
    anyio.ClosedResourceError,
)

# The MCP SDK translates a closed stdio dispatcher into this protocol-error
# sentinel before the child runtime sees it. Keep the match exact: an arbitrary
# MCPError remains an application failure and must not trigger replay.
#: A restarted streamable-http child no longer knows the session id and
#: answers 404 with the JSON-RPC body ``INVALID_REQUEST "Session not found"``;
#: the current MCP client surfaces that body as is (ARBORA-FLEET-R040.2).
_SESSION_DEAD_SIGNATURES = frozenset(
    {
        (-32000, "connection closed"),
        (-32600, "session terminated"),
        (32600, "session terminated"),
        (-32600, "session not found"),
    }
)


def is_session_dead(exc: BaseException) -> bool:
    """Whether ``exc`` means the child's streamable-http session is gone — e.g.
    the backend redeployed and no longer recognizes the session id.

    The MCP client raises an exact ``Session terminated`` error for a
    server-terminated session (the legacy adapter used ``32600`` while the
    current JSON-RPC ``INVALID_REQUEST`` code is ``-32600``). Its stdio
    dispatcher uses the exact ``MCPError(code=-32000, "Connection closed")``
    sentinel when the child pipe exits. These verified signatures are
    *transport* failures (the connection must be rebuilt); arbitrary protocol
    errors are application failures and remain non-retryable."""
    if not isinstance(exc, MCPError):
        return False
    err = getattr(exc, "error", None)
    signature = (
        getattr(err, "code", None),
        str(getattr(err, "message", "") or exc).lower(),
    )
    return signature in _SESSION_DEAD_SIGNATURES


def _exc_leaves(exc: BaseException) -> list[BaseException]:
    """Flatten a (possibly nested) ``BaseExceptionGroup`` to its leaf exceptions.

    A child that crashes mid-call surfaces through anyio as a
    ``BaseExceptionGroup`` whose own ``str()`` is empty/opaque, hiding the real
    transport error inside — so callers must inspect the leaves.
    """
    if isinstance(exc, BaseExceptionGroup):
        out: list[BaseException] = []
        for sub in exc.exceptions:
            out.extend(_exc_leaves(sub))
        return out
    return [exc]


def is_transient_child_death(exc: BaseException) -> bool:
    """Whether ``exc`` is a *retryable* child death — the child process crashed/
    exited mid-call, the pipe closed, or the session was terminated (redeploy).

    Unlike an application tool error (a live child answering with an error), this
    means the connection must be rebuilt and the call re-issued on a fresh
    generation. Covers ``is_session_dead`` plus any ``TRANSPORT_EXCEPTIONS`` leaf
    (including ones wrapped in a ``BaseExceptionGroup`` from the anyio task group)
    — exactly the mid-call-crash case that previously surfaced as an empty
    ``Error executing tool:`` instead of self-healing.
    """
    return any(
        is_session_dead(e) or isinstance(e, TRANSPORT_EXCEPTIONS)
        for e in _exc_leaves(exc)
    )


# Reconnect backoff defaults (overridable per-runtime for tests): exponential
# growth from BASE up to CAP, multiplied by uniform jitter so a fleet of
# children never thunders back in lockstep.
RESTART_BACKOFF_BASE = 0.5
RESTART_BACKOFF_CAP = 30.0
_JITTER_RANGE = (0.5, 1.5)

# How long a call will wait for a restarting child to come back before it
# fails fast (bounded further by the child's queue timeout).
_READY_WAIT_CEILING = 5.0

# After a child died mid-call, how long the single in-call retry waits for the
# respawned generation to come back (a cold child rebuilds its engine, which
# takes longer than the fast-fail ceiling). Bounded so a caller is never stuck.
_RECOVERY_WAIT = 45.0

#: ``connect`` contract: open all transports/sessions on the given stack and
#: return ``(sessions, tools)``. The stack is owned (entered AND exited) by
#: the supervisor task, which keeps anyio cancel scopes single-task.
ConnectFn = Callable[
    [contextlib.AsyncExitStack], Awaitable[tuple[list[Any], list[Any]]]
]

#: Invoked after a recovered connection generation has listed its tools but
#: before the runtime accepts calls on that generation.  The multiplexer uses
#: this to replace its cached forwarding schemas without polling a provider on
#: every tool call.
GenerationCallback = Callable[[list[Any]], Awaitable[None]]


@dataclass(frozen=True)
class _ToolCallFence:
    """Keep one attempt's generation, admission check and schema preflight together."""

    generation_marker: int | None
    before_send: Callable[[int, str | None], None] | None
    preflight: Callable[[Any], Awaitable[None]] | None


class _GenerationChanged(RuntimeError):
    """Internal fence: a request snapshot became stale before send."""


# ---------------------------------------------------------------------------
# Typed errors — callers (and the multiplexer's error envelope) can tell
# *why* a child call failed without parsing prose.
# ---------------------------------------------------------------------------


class MCPChildError(RuntimeError):
    """Base class for typed per-child multiplexer failures."""

    def __init__(self, server: str, message: str) -> None:
        self.server = server
        super().__init__(message)


class MCPChildBusyError(MCPChildError):
    """The child's concurrency slots stayed full past the queue timeout."""


class MCPChildCallTimeoutError(MCPChildError):
    """The child accepted the call but did not answer within the call timeout.

    The abandoned call is detached: it keeps its concurrency slot until the
    child actually finishes (or the session dies), so a wedged child applies
    backpressure instead of corrupting the shared session."""


class _PreflightDeadlineExpired(MCPChildCallTimeoutError):
    """The local dispatch deadline expired before any provider invocation."""


#: The way out of a failed child, for whoever reads the refusal.
TRY_AGAIN = "An administrator has it tried again with fleet.server.enable."


class MCPChildUnavailableError(MCPChildError):
    """The child is not serving calls (restarting after a crash, or failed)."""

    def __init__(self, server: str, state: str, message: str) -> None:
        self.state = state
        super().__init__(server, message)


class MCPChildCircuitOpenError(MCPChildError):
    """The child's circuit breaker is open — failing fast, not forwarding."""


class _BreakerOpenSignal(ConnectionError):
    """Internal: what the shared breaker raises before it is re-typed with
    the child's name as :class:`MCPChildCircuitOpenError`."""


class ChildCircuitBreaker(_CircuitBreaker):
    """Arbora transport breaker state machine, per multiplexer child.

    Same closed/open/half-open semantics and thread-safety; only the wording
    and the exported gauge differ (per-child ``server`` label instead of the
    engine ``endpoint`` label)."""

    error_cls = _BreakerOpenSignal
    subject = "MCP child server"

    def _export_state(self) -> None:
        MCP_CHILD_BREAKER_STATE.labels(server=self.endpoint).set(self._state_value())


def _cfg_value(cfg: dict[str, Any], key: str, fallback: Any) -> Any:
    """Per-server config override with a global-config fallback."""
    value = cfg.get(key)
    return fallback if value is None else value


def _bounded_int(value: Any, *, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} is outside the safety boundary")
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} is outside the safety boundary") from None
    if not minimum <= parsed <= maximum:
        raise ValueError(f"{field} is outside the safety boundary")
    return parsed


def _bounded_float(value: Any, *, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} is outside the safety boundary")
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} is outside the safety boundary") from None
    if not math.isfinite(parsed) or not minimum <= parsed <= maximum:
        raise ValueError(f"{field} is outside the safety boundary")
    return parsed


class ChildRuntime:
    """Hardened call path + lifecycle supervisor for ONE child MCP server.

    Owns the child's live session pool, the per-server semaphore, and (when
    constructed with a ``connect`` factory) the supervisor task that restarts
    crashed connections. The multiplexer routes every proxied tool call
    through :meth:`call_tool`.
    """

    def __init__(
        self,
        name: str,
        cfg: dict[str, Any] | None = None,
        *,
        connect: ConnectFn | None = None,
        max_concurrency: int | None = None,
        queue_timeout: float | None = None,
        restart_backoff_base: float = RESTART_BACKOFF_BASE,
        restart_backoff_cap: float = RESTART_BACKOFF_CAP,
        session_max_age: float | None = None,
        on_generation: GenerationCallback | None = None,
        confirmations: PlanConfirmations,
        config: RuntimeConfig,
    ) -> None:
        self.name = name
        # ARBORA-HOST-R039.2: the fleet's armed plan confirmations.
        self._confirmations = confirmations
        self.cfg = dict(cfg or {})

        self.max_concurrency = _bounded_int(
            max_concurrency
            if max_concurrency is not None
            else _cfg_value(
                self.cfg, "max_concurrency", config.mcp_child_max_concurrency
            ),
            field="max_concurrency",
            minimum=1,
            maximum=128,
        )
        self.queue_timeout = _bounded_float(
            queue_timeout
            if queue_timeout is not None
            else _cfg_value(self.cfg, "queue_timeout", config.mcp_child_queue_timeout),
            field="queue_timeout",
            minimum=0.001,
            maximum=300.0,
        )
        # Per-call ceiling: the server's ``call_timeout``, else 300 s. The
        # ``timeout`` key is the connect/handshake budget and never caps a
        # call (ARBORA-FLEET-R075). <=0 disables the ceiling.
        self.call_timeout = _bounded_float(
            _cfg_value(self.cfg, "call_timeout", 300.0),
            field="call_timeout",
            minimum=0.001,
            maximum=3_600.0,
        )
        self.connect_timeout = _bounded_float(
            self.cfg.get("timeout", 300.0),
            field="connect_timeout",
            minimum=0.001,
            maximum=3_600.0,
        )
        self.max_restarts = _bounded_int(
            _cfg_value(self.cfg, "max_restarts", config.mcp_child_max_restarts),
            field="max_restarts",
            minimum=0,
            maximum=100,
        )
        self.restart_window = _bounded_float(
            _cfg_value(self.cfg, "restart_window", config.mcp_child_restart_window),
            field="restart_window",
            minimum=0.001,
            maximum=86_400.0,
        )
        self.restart_backoff_base = _bounded_float(
            restart_backoff_base,
            field="restart_backoff_base",
            minimum=0.001,
            maximum=300.0,
        )
        self.restart_backoff_cap = _bounded_float(
            restart_backoff_cap,
            field="restart_backoff_cap",
            minimum=self.restart_backoff_base,
            maximum=3_600.0,
        )

        # Per-child circuit breaker (shared OS-5.23 state machine; thread-safe
        # by construction, trivially so on the multiplexer's single loop).
        self.breaker = ChildCircuitBreaker(
            name,
            threshold=_bounded_int(
                _cfg_value(
                    self.cfg, "breaker_threshold", config.mcp_child_breaker_threshold
                ),
                field="breaker_threshold",
                minimum=0,
                maximum=100,
            ),
            cooldown=_bounded_float(
                _cfg_value(
                    self.cfg, "breaker_cooldown", config.mcp_child_breaker_cooldown
                ),
                field="breaker_cooldown",
                minimum=0.001,
                maximum=3_600.0,
            ),
        )

        self._semaphore: asyncio.Semaphore | None = asyncio.Semaphore(
            self.max_concurrency
        )
        self._sessions: list[Any] = []
        # Monotonic per-runtime generation fencing for requests that must not
        # be replayed after a reconnect. The task multiplexer also binds its
        # catalog/runtime epoch around this marker.
        self._generation = 0
        self._task_generation_secret: str | None = None
        self._rr_index = 0
        self._in_flight = 0
        self._queued = 0
        # Calls whose caller timed out (outcome already recorded as
        # ``timeout``); their completion must not double-count the call.
        self._abandoned: set[asyncio.Future] = set()

        # Lifecycle (restart-on-crash supervisor)
        self._connect = connect
        self._on_generation = on_generation
        self.state: ChildState = CHILD_INITIAL
        self.restart_count = 0
        self._restart_times: deque[float] = deque()
        self._ready = asyncio.Event()
        self._stop_generation: asyncio.Event | None = None
        self._supervisor: asyncio.Task | None = None
        # Recycle this generation before its bearer expires (None = never): a
        # service-authenticated child session is authed once at connect and its
        # result stream then stays open, so it must reconnect before the token
        # TTL elapses or in-flight calls wedge (CONCEPT:MERISTEM-OS.identity.so-jwt-protected-children).
        self.session_max_age = (
            None
            if session_max_age is None
            else _bounded_float(
                session_max_age,
                field="session_max_age",
                minimum=0.001,
                maximum=86_400.0,
            )
        )
        self._generation_started_at = 0.0
        # Set when a generation is torn down for a PLANNED token recycle (not a
        # crash): the supervisor then reconnects immediately without counting it
        # toward the restart budget or applying crash backoff.
        self._recycle_requested = False

    # ------------------------------------------------------------------
    # Session binding
    # ------------------------------------------------------------------

    def adopt_sessions(self, sessions: list[Any]) -> None:
        """Bind already-connected client session(s) to this runtime.

        Used when the connection lifecycle is owned elsewhere (no supervisor:
        no auto-restart, matching the pre-hardening behaviour)."""
        self._sessions = list(sessions)
        self._generation += 1
        self._fire(ChildEvent.CONNECT)
        self._ready.set()

    @property
    def generation(self) -> int:
        """Return the active connection generation marker."""

        return self._generation

    def task_generation_snapshot(self) -> tuple[int, str | None]:
        """Return one atomic generation/channel snapshot for a task request."""

        return self._generation, self._task_generation_secret

    @property
    def primary_session(self) -> Any | None:
        return self._sessions[0] if self._sessions else None

    @property
    def in_flight(self) -> int:
        return self._in_flight

    @property
    def queued(self) -> int:
        return self._queued

    def _pick_session(self) -> Any:
        if not self._sessions:
            raise self._unavailable(
                self.state,
                f"Child server '{self.name}' has no active session "
                f"(state={self.state})",
            )
        session = self._sessions[self._rr_index % len(self._sessions)]
        self._rr_index += 1
        return session

    # ------------------------------------------------------------------
    # Lifecycle — supervisor task owns each connection generation
    # ------------------------------------------------------------------

    async def start(self) -> list[Any]:
        """Start the supervisor and wait for the first generation's tools.

        Raises whatever the first connect attempt raised (incl.
        ``TimeoutError`` after ``connect_timeout``); a boot failure does NOT
        enter the restart cycle — the child is simply not loaded, exactly as
        before the hardening layer."""
        if self._connect is None:
            raise RuntimeError(
                f"ChildRuntime('{self.name}') has no connect factory; "
                "bind sessions via adopt_sessions() instead."
            )
        first: asyncio.Future = asyncio.get_running_loop().create_future()
        self._start_supervisor(first)
        try:
            return await first
        except BaseException:
            await self.aclose()
            raise

    def _start_supervisor(self, first: asyncio.Future | None) -> None:
        """Start the owner of the shared connection as nobody (ARBORA-FLEET-R021.4).

        The request that mounts a child is the first of many. The connection outlives it
        and serves everybody, also after a reconnect. So the task takes nothing over from
        that request: no actor, session, token or approval.
        """
        self._supervisor = asyncio.create_task(
            self._supervise(first),
            name=f"mcp-child-supervisor-{self.name}",
            context=contextvars.Context(),
        )

    async def _supervise(self, first: asyncio.Future | None) -> None:
        """Run connection generations until closed or parked as failed.

        Each generation's transports/sessions live on an ``AsyncExitStack``
        that is entered AND exited inside this task, so anyio cancel scopes
        (stdio_client, streamablehttp_client) never cross task boundaries."""
        assert self._connect is not None
        backoff = self.restart_backoff_base
        while self.state is not ChildState.CLOSED:
            try:
                first = await self._run_generation(first)
                backoff = self.restart_backoff_base
            except asyncio.CancelledError:
                raise
            except BaseException as e:
                logger.warning("_supervise failed", exc_info=True)
                if self._report_first_failure(first, e):
                    return
                self._log_reconnect_failure(e)
            finally:
                self._ready.clear()
                self._sessions = []
                self._task_generation_secret = None
            if self.state is ChildState.CLOSED:
                return
            plan = self._restart_plan(backoff)
            if plan is None:
                return
            backoff, delay = plan
            if delay <= 0:
                continue
            await asyncio.sleep(delay)

    async def _run_generation(
        self, first: asyncio.Future | None
    ) -> asyncio.Future | None:
        """Connect, publish, and own one child generation until it stops."""
        assert self._connect is not None
        async with contextlib.AsyncExitStack() as stack:
            sessions, tools = await asyncio.wait_for(
                self._connect(stack), timeout=self.connect_timeout
            )
            self._sessions = list(sessions)
            self._generation += 1
            self._generation_started_at = time.monotonic()
            self._fire(ChildEvent.CONNECT)
            self.breaker.record_success()
            self._stop_generation = asyncio.Event()
            if first is not None:
                first.set_result(tools)
                first = None
            else:
                await self._notify_generation(tools)
                logger.info(
                    "Child server '%s' recovered after restart #%d",
                    self.name,
                    self.restart_count,
                )
            # Do not route a call through a new session until the multiplexer
            # has refreshed its schema or recorded the refresh failure.
            self._ready.set()
            await self._stop_generation.wait()
        return first

    def _report_first_failure(
        self, first: asyncio.Future | None, exc: BaseException
    ) -> bool:
        """Report a boot failure to ``start`` and distinguish it from recovery.

        ARBORA-FLEET-R040.2: once the boot generation has answered ``start``,
        its future is done. A later generation failure is a recovery, never a
        second boot report; reporting it would raise ``InvalidStateError`` and
        end the supervisor, so the child would never reconnect.
        """
        if first is None or first.done():
            return False
        self._fire(ChildEvent.FAIL)
        first.set_exception(exc)
        return True

    def _log_reconnect_failure(self, exc: BaseException) -> None:
        """Log a reconnect failure without exposing provider-owned details.

        A refusal that no new try can change uses up the whole restart budget. A refused
        address is tried again when its name leads elsewhere (ARBORA-FLEET-R101.49).
        """
        from arbora.fleet.reachable_address import note_refused

        note_refused(self.name, exc)
        final = bool(getattr(exc, "final", False))
        self._restart_times.extend([time.monotonic()] * final * (self.max_restarts + 1))
        logger.warning(
            "Reconnect to child server failed (%s: %s)",
            type(exc).__name__,
            redact_for_log(exc),
        )

    def _restart_plan(self, backoff: float) -> tuple[float, float] | None:
        """Return the next backoff/delay, or ``None`` when restart is exhausted."""
        if self._recycle_requested:
            self._recycle_requested = False
            self._fire(ChildEvent.DISCONNECT)
            return backoff, 0.0
        now = time.monotonic()
        self._restart_times.append(now)
        while self._restart_times and self._restart_times[0] < (
            now - self.restart_window
        ):
            self._restart_times.popleft()
        if self.max_restarts <= 0 or len(self._restart_times) > self.max_restarts:
            self._fire(ChildEvent.FAIL)
            logger.error(
                "Child server '%s' exceeded %d restarts in %.0fs — marking failed "
                "(calls now fail fast). Fix the child, then try it again with "
                "fleet.server.enable.",
                self.name,
                self.max_restarts,
                self.restart_window,
            )
            return None
        self.restart_count += 1
        self._on_restart()
        delay = min(backoff, self.restart_backoff_cap) * random.uniform(  # nosec B311 - backoff jitter, not crypto
            *_JITTER_RANGE
        )
        next_backoff = min(backoff * 2, self.restart_backoff_cap)
        self._fire(ChildEvent.DISCONNECT)
        logger.warning(
            "Restarting child server '%s' in %.2fs (restart #%d)",
            self.name,
            delay,
            self.restart_count,
        )
        return next_backoff, delay

    def _fire(self, event: ChildEvent) -> None:
        """Apply ``event``; the only writer of the child state.

        A closed runtime ignores every event but its own close: a supervisor
        that was mid-connect when the owner shut it down must not revive it.
        """
        if self.state is ChildState.CLOSED:
            return
        target = child_transition(self.state, event)
        if target != self.state:
            logger.info("Child server '%s': %s -> %s", self.name, self.state, target)
        self.state = target

    async def _notify_generation(self, tools: list[Any]) -> None:
        """Refresh owner metadata after a successful non-initial generation.

        The child transport is healthy even when an observer cannot update its
        own cache.  Keep that failure isolated to the observer: the callback
        records its own fail-closed state and the runtime remains available for
        unrelated children and future recovery attempts.
        """
        if self._on_generation is None:
            return
        try:
            await self._on_generation(tools)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "Child server '%s' generation observer failed (exception_type=%s): %s",
                self.name,
                type(exc).__name__,
                redact_for_log(exc),
                exc_info=True,
            )

    def _record(self, outcome: str) -> None:
        MCP_CHILD_CALLS.labels(server=self.name, outcome=outcome).inc()

    def _on_restart(self) -> None:
        """Restart side-effects: counted on the OS-5.23 metrics registry."""
        MCP_CHILD_RESTARTS.labels(server=self.name).inc()

    def request_restart(self, reason: str = "") -> None:
        """Tear down the current generation and reconnect (supervised only)."""
        if self._supervisor is None or self.state is not ChildState.UP:
            return
        logger.warning(
            "Child server '%s' transport failure%s — recycling connection",
            self.name,
            f" ({reason})" if reason else "",
        )
        self._fire(ChildEvent.DISCONNECT)
        self._ready.clear()
        if self._stop_generation is not None:
            self._stop_generation.set()

    async def recover(self, reason: str) -> bool:
        """Re-establish a dead session once, waiting a bounded time for it.

        Returns ``True`` when a fresh generation is ready. A runtime without a
        supervisor (externally owned sessions) cannot reconnect and returns
        ``False`` at once, so the caller raises the original failure.
        """
        if self.state is ChildState.CLOSED or self._supervisor is None:
            return False
        generation = self._generation
        self.request_restart(reason=reason)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(
                self._ready.wait(),
                timeout=min(self.connect_timeout, _RECOVERY_WAIT),
            )
        return self._ready.is_set() and self._generation != generation

    def retry(self) -> bool:
        """Connect a failed child once more, with a new restart budget.

        A person asks for it (``fleet.server.enable``). In every other state there is
        nothing to try: the answer is ``False`` and nothing changes.
        """
        if self.state is not ChildState.FAILED:
            return False
        self._fire(ChildEvent.RETRY)
        self._restart_times.clear()
        self._start_supervisor(None)
        return True

    def request_recycle(self) -> None:
        """Tear down + reconnect for a PLANNED token refresh (supervised only).

        Unlike :meth:`request_restart`, this is not a crash: the supervisor
        reconnects immediately without counting it toward the restart budget or
        applying backoff, so a child can recycle every token window indefinitely
        without being parked as ``failed``."""
        if self._supervisor is None or self.state is not ChildState.UP:
            return
        logger.info(
            "Child server '%s' recycling session before token expiry", self.name
        )
        self._recycle_requested = True
        self._fire(ChildEvent.DISCONNECT)
        self._ready.clear()
        if self._stop_generation is not None:
            self._stop_generation.set()

    def _unavailable(self, state: str, message: str) -> MCPChildUnavailableError:
        self._record("unavailable")
        return MCPChildUnavailableError(self.name, state, message)

    async def _await_ready(self) -> None:
        """Gate calls on child availability with a brief recovery wait."""
        if self.state is ChildState.FAILED:
            raise self._unavailable(
                "failed",
                f"Child server '{self.name}' is marked FAILED after "
                f"{self.restart_count} restarts; not accepting calls. {TRY_AGAIN}",
            )
        if self._ready.is_set():
            return
        wait = min(self.queue_timeout, _READY_WAIT_CEILING)
        try:
            await asyncio.wait_for(self._ready.wait(), timeout=wait)
        except TimeoutError:
            raise self._unavailable(
                self.state,
                f"Child server '{self.name}' is {self.state} (restart "
                f"#{self.restart_count}); still unavailable after waiting "
                f"{wait}s. Retry shortly.",
            ) from None
        if self.state is ChildState.FAILED:
            raise self._unavailable(
                "failed",
                f"Child server '{self.name}' is marked FAILED after "
                f"{self.restart_count} restarts; not accepting calls. {TRY_AGAIN}",
            )

    async def aclose(self) -> None:
        """Shut the runtime down: stop the generation and the supervisor."""
        self._fire(ChildEvent.CLOSE)
        self._ready.clear()
        if self._stop_generation is not None:
            self._stop_generation.set()
        if self._supervisor is not None:
            self._supervisor.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._supervisor
            self._supervisor = None
        self._sessions = []
        self._task_generation_secret = None

    # ------------------------------------------------------------------
    # Bounded-concurrency slot management
    # ------------------------------------------------------------------

    async def _acquire_slot(self) -> None:
        """Take a concurrency slot, queueing at most ``queue_timeout`` seconds."""
        if self._semaphore is None:
            return
        if self._semaphore.locked():
            self._queued += 1
            MCP_CHILD_QUEUE_DEPTH.labels(server=self.name).set(self._queued)
            try:
                await asyncio.wait_for(
                    self._semaphore.acquire(), timeout=self.queue_timeout
                )
            except TimeoutError:
                self._record("busy")
                raise MCPChildBusyError(
                    self.name,
                    f"Child server '{self.name}' is at its concurrency limit "
                    f"({self.max_concurrency} in-flight calls); call queued "
                    f"longer than {self.queue_timeout}s. Retry later or raise "
                    "'max_concurrency' for this server in AgentComponent configuration.",
                ) from None
            finally:
                self._queued -= 1
                MCP_CHILD_QUEUE_DEPTH.labels(server=self.name).set(self._queued)
        else:
            await self._semaphore.acquire()

    def _release_slot(self) -> None:
        if self._semaphore is not None:
            self._semaphore.release()

    # ------------------------------------------------------------------
    # Call path
    # ------------------------------------------------------------------

    def _finish_call(self, task: asyncio.Task) -> None:
        """Slot bookkeeping when the underlying child call actually completes.

        Runs even when the awaiting caller timed out or was cancelled: the
        slot belongs to the *child-side* call, so it is only returned once the
        child has truly finished — a wedged child exerts backpressure rather
        than letting abandoned calls stack up invisibly."""
        self._in_flight -= 1
        self._release_slot()
        abandoned = task in self._abandoned
        self._abandoned.discard(task)
        if task.cancelled():
            return
        exc = task.exception()  # consume so abandoned failures don't warn
        if exc is None:
            self.breaker.record_success()
            if not abandoned:  # abandoned calls were already counted (timeout)
                self._record("ok")
            return
        self._finish_call_failure(exc, abandoned)

    def _finish_call_failure(self, exc: BaseException, abandoned: bool) -> None:
        """Classify completed failures without treating local expiry as dead transport."""
        if isinstance(exc, _PreflightDeadlineExpired):
            return  # The preflight owner already accounted for this local timeout.
        if isinstance(exc, TRANSPORT_EXCEPTIONS) or is_session_dead(exc):
            # Dead pipe / closed stream / terminated session: the child is gone,
            # not erroring. Rebuild the connection (a redeployed backend drops
            # the session, which would otherwise wedge every later call).
            self.breaker.record_failure()
            if not abandoned:
                self._record("transport_error")
            reason = (
                "session_terminated" if is_session_dead(exc) else type(exc).__name__
            )
            self.request_restart(reason=reason)
        else:
            # Application-level tool error: the child answered, so the
            # breaker stays closed (mirrors the OS-5.23 engine guard).
            if not abandoned:
                self._record("error")
            logger.debug(
                "Child '%s' call finished with %s after the caller detached",
                self.name,
                type(exc).__name__,
            )

    async def _recycle_if_stale(self) -> None:
        """Reconnect before the current generation's bearer token expires.

        A no-op unless this child has a ``session_max_age`` (set only for
        service-authenticated remote children) and a live, supervised generation
        that has outlived it. Lazy (checked on the call path, not a background
        timer) so idle children cost nothing and only an actively-used child
        reconnects, exactly once per token window, just before a call."""
        if (
            self.session_max_age is None
            or self._supervisor is None
            or self.state is not ChildState.UP
            or self._generation_started_at <= 0.0
        ):
            return
        if (time.monotonic() - self._generation_started_at) < self.session_max_age:
            return
        self.request_recycle()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(
                self._ready.wait(), timeout=min(self.connect_timeout, _RECOVERY_WAIT)
            )

    async def call_tool(
        self,
        original_name: str,
        arguments: dict[str, Any],
        *,
        retry_on_transient: bool = True,
        generation_marker: int | None = None,
        before_send: Callable[[int, str | None], None] | None = None,
        preflight: Callable[[Any], Awaitable[None]] | None = None,
    ) -> Any:
        """Forward one tool call to the child under the per-server limits.

        Cancellation-safe: the child-side call runs in its own task and is
        shielded from the caller. A caller timeout/cancel detaches cleanly —
        the shared session keeps its request/response bookkeeping intact and
        the concurrency slot is released only when the child finishes.

        Self-healing: if the child's session was terminated (e.g. the backend
        redeployed), explicitly retryable calls may run once on the fresh
        generation. Callers that cannot safely replay an uncertain operation
        disable that retry; a generation-bound call is rechecked before send."""
        # Recycle a service-authenticated session before its bearer expires, so
        # the call never lands on a session whose auth context has died (which
        # would wedge it until call_timeout instead of erroring).
        await self._recycle_if_stale()
        # The recovery check refuses every attempt after the first, so the
        # loop only repeats once and always ends by returning or raising.
        attempt = 0
        while True:
            try:
                return await self._call_once(
                    original_name,
                    arguments,
                    _ToolCallFence(generation_marker, before_send, preflight),
                )
            except BaseException as exc:
                if not await self._recover_tool_call(exc, retry_on_transient, attempt):
                    raise
                generation_marker = self._retry_generation_marker(generation_marker)
                attempt += 1

    def _retry_generation_marker(self, marker: int | None) -> int | None:
        """Rebind an explicitly marked retry to the recovered generation."""
        return None if marker is None else self.generation

    async def _recover_tool_call(
        self, exc: BaseException, retry_on_transient: bool, attempt: int
    ) -> bool:
        """Recycle failed transport and await only an explicitly permitted retry."""
        if isinstance(exc, _GenerationChanged) or not is_transient_child_death(exc):
            return False
        self.request_restart(reason="transient_child_death")
        if not retry_on_transient or attempt != 0:
            return False
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(
                self._ready.wait(),
                timeout=min(self.connect_timeout, _RECOVERY_WAIT),
            )
        return True

    async def call_request(
        self,
        request: Any | None,
        result_type: Any,
        *,
        retry_on_transient: bool = True,
        generation_marker: int | None = None,
        request_factory: Callable[[int, str | None], Any] | None = None,
        before_send: Callable[[int, str | None], None] | None = None,
        ask: Callable[[], Awaitable[None]] | None = None,
    ) -> Any:
        """Forward one typed non-tool request through the child runtime.

        Native FastMCP Tasks methods are protocol requests rather than tools,
        so they cannot use :meth:`call_tool`.  Keep the exact same bounded
        semaphore, timeout, breaker, and restart/retry path instead of letting
        task polling bypass child resource protection.
        """

        await self._recycle_if_stale()
        attempt = 0
        while True:
            try:
                return await self._call_request_once(
                    request,
                    result_type,
                    generation_marker=generation_marker,
                    request_factory=request_factory,
                    before_send=before_send,
                    ask=ask,
                )
            except BaseException as exc:
                if (
                    request_factory is not None
                    and attempt == 0
                    and isinstance(exc, _GenerationChanged)
                ):
                    attempt += 1
                    continue
                if (
                    retry_on_transient
                    and attempt == 0
                    and is_transient_child_death(exc)
                ):
                    self.request_restart(reason="transient_child_death")
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(
                            self._ready.wait(),
                            timeout=min(self.connect_timeout, _RECOVERY_WAIT),
                        )
                    attempt += 1
                    continue
                raise

    async def _call_once(
        self,
        original_name: str,
        arguments: dict[str, Any],
        fence: _ToolCallFence,
    ) -> Any:
        """One forwarding attempt (the body the retry loop wraps)."""
        probe_claimed = self._begin_request()
        (
            session,
            snapshot_generation,
            snapshot_secret,
        ) = await self._reserve_tool_session(
            fence.generation_marker, fence.before_send, probe_claimed
        )
        return await self._send_tool(
            session,
            original_name,
            arguments,
            fence,
            snapshot_generation,
            snapshot_secret,
            probe_claimed,
        )

    async def _reserve_tool_session(
        self,
        generation_marker: int | None,
        before_send: Callable[[int, str | None], None] | None,
        probe_claimed: bool,
    ) -> tuple[Any, int, str | None]:
        """Reserve one slot and select the same generation checked after waiting."""
        try:
            await self._await_ready()
            snapshot_generation, snapshot_secret = self.task_generation_snapshot()
            await self._acquire_slot()
        except BaseException:
            if probe_claimed:
                self.breaker.record_failure()
            raise
        try:
            if generation_marker is None and before_send is None:
                session = self._pick_session()
            else:
                session = self._select_request_session(
                    generation_marker,
                    snapshot_generation,
                    snapshot_secret,
                    before_send,
                )
        except BaseException:
            self._release_slot()
            if probe_claimed:
                self.breaker.record_failure()
            raise
        return session, snapshot_generation, snapshot_secret

    def _check_tool_preflight(
        self,
        generation_marker: int | None,
        snapshot_generation: int,
        snapshot_secret: str | None,
        before_send: Callable[[int, str | None], None] | None,
    ) -> None:
        """Fence a completed preflight before any provider call begins."""
        expected = (
            snapshot_generation if generation_marker is None else generation_marker
        )
        if self._generation != expected:
            raise _GenerationChanged(
                f"Child server '{self.name}' changed connection generation during a preflight"
            )
        if before_send is not None:
            before_send(snapshot_generation, snapshot_secret)

    async def _prepare_tool_dispatch(
        self,
        session: Any,
        fence: _ToolCallFence,
        generation: int,
        secret: str | None,
        assert_active: Callable[[], None],
        probe_claimed: bool,
    ) -> None:
        """Settle a claimed probe when preflight terminates without dispatch."""
        if fence.preflight is None:
            return
        try:
            await fence.preflight(session)
            assert_active()
            self._check_tool_preflight(
                fence.generation_marker, generation, secret, fence.before_send
            )
        except BaseException as exc:
            self._settle_preflight_failure(exc, probe_claimed)
            raise

    def _settle_preflight_failure(
        self, exc: BaseException, probe_claimed: bool
    ) -> None:
        """Account once for local expiry, or settle a cancelled/refused probe."""
        if isinstance(exc, _PreflightDeadlineExpired):
            self.breaker.record_failure()
            self._record("timeout")
        else:
            self._settle_preflight_probe(probe_claimed)

    def _settle_preflight_probe(self, probe_claimed: bool) -> None:
        """Reopen an unresolved probe without replaying the refused operation."""
        if probe_claimed and self.breaker.state is BreakerState.HALF_OPEN:
            self.breaker.record_failure()

    def _tool_call_deadline(self) -> float | None:
        """Capture the caller's deadline before scheduling the shielded attempt."""
        if self.call_timeout <= 0:
            return None
        return asyncio.get_running_loop().time() + self.call_timeout

    def _assert_tool_dispatch_active(
        self, owner: asyncio.Task | None, deadline: float | None, abandoned: bool
    ) -> None:
        """Observe cancellation and expiry even before the caller's handler runs."""
        if abandoned or (owner is not None and owner.cancelling()):
            raise asyncio.CancelledError
        if deadline is not None and asyncio.get_running_loop().time() >= deadline:
            raise _PreflightDeadlineExpired(
                self.name, "tool call deadline expired before dispatch"
            )

    async def _send_tool(
        self,
        session: Any,
        original_name: str,
        arguments: dict[str, Any],
        fence: _ToolCallFence,
        snapshot_generation: int,
        snapshot_secret: str | None,
        probe_claimed: bool,
    ) -> Any:
        """Retain the slot through preflight, dispatch and detached completion."""
        from arbora.fleet.admitted_lists import serves_tool
        from arbora.fleet.child_send import send_to_child

        self._in_flight += 1
        preflight_abandoned = False
        owner = asyncio.current_task()
        deadline = self._tool_call_deadline()

        async def invoke() -> Any:
            await self._prepare_tool_dispatch(
                session,
                fence,
                snapshot_generation,
                snapshot_secret,
                lambda: self._assert_tool_dispatch_active(
                    owner, deadline, preflight_abandoned
                ),
                probe_claimed,
            )
            # ARBORA-FLEET-R015.2: a plan-confirmed destructive call arms this
            # session to answer the connector's confirmation request.
            async with self._confirmations.armed(session, original_name):
                return await send_to_child(
                    session, original_name, arguments, partial(serves_tool, self.cfg)
                )

        inner = asyncio.ensure_future(invoke())
        inner.add_done_callback(self._finish_call)
        try:
            if self.call_timeout > 0:
                return await asyncio.wait_for(
                    asyncio.shield(inner), timeout=self.call_timeout
                )
            return await asyncio.shield(inner)
        except TimeoutError:
            preflight_abandoned = True
            # Consecutive timeouts count toward opening the circuit; if the
            # detached call eventually succeeds, its completion closes it.
            self._record_tool_timeout(inner)
            raise MCPChildCallTimeoutError(
                self.name,
                f"Tool '{original_name}' on child server '{self.name}' did "
                f"not answer within {self.call_timeout}s; the call was "
                f"detached and its slot is held until the child finishes.",
            ) from None
        except asyncio.CancelledError:
            preflight_abandoned = True
            raise

    def _record_tool_timeout(self, inner: asyncio.Task) -> None:
        """Do not recount local expiry when the outer timeout wins delivery."""
        if inner.done() and not inner.cancelled():
            if isinstance(inner.exception(), _PreflightDeadlineExpired):
                return
        self.breaker.record_failure()
        self._record("timeout")
        if not inner.done():
            self._abandoned.add(inner)

    async def _call_request_once(
        self,
        request: Any,
        result_type: Any,
        *,
        generation_marker: int | None = None,
        request_factory: Callable[[int, str | None], Any] | None = None,
        before_send: Callable[[int, str | None], None] | None = None,
        ask: Callable[[], Awaitable[None]] | None = None,
    ) -> Any:
        """One typed non-tool request attempt under runtime limits."""

        probe_claimed = self._begin_request()
        try:
            request, snapshot_generation, snapshot_secret = await self._prepare_request(
                request, request_factory
            )
        except BaseException:
            if probe_claimed:
                self.breaker.record_failure()
            raise
        try:
            session = self._select_request_session(
                generation_marker,
                snapshot_generation,
                snapshot_secret,
                before_send,
            )
        except BaseException:
            self._release_slot()
            if probe_claimed:
                self.breaker.record_failure()
            raise
        return await self._send_request(session, request, result_type, ask)

    def _begin_request(self) -> bool:
        """Enter the breaker and return whether this call owns its probe slot."""
        try:
            self.breaker.before_call()
        except _BreakerOpenSignal:
            self._record("short_circuited")
            raise MCPChildCircuitOpenError(self.name, "circuit_open") from None
        return self.breaker.state is BreakerState.HALF_OPEN

    async def _prepare_request(
        self,
        request: Any | None,
        request_factory: Callable[[int, str | None], Any] | None,
    ) -> tuple[Any, int, str | None]:
        """Build one request against a ready generation and reserve a slot."""
        await self._await_ready()
        snapshot_generation, snapshot_secret = self.task_generation_snapshot()
        if request_factory is not None:
            request = request_factory(snapshot_generation, snapshot_secret)
        if request is None:
            raise ValueError("a task request or request factory is required")
        await self._acquire_slot()
        return request, snapshot_generation, snapshot_secret

    def _select_request_session(
        self,
        generation_marker: int | None,
        snapshot_generation: int,
        snapshot_secret: str | None,
        before_send: Callable[[int, str | None], None] | None,
    ) -> Any:
        """Fence a request to its generation and choose the child session."""
        expected_generation = (
            generation_marker if generation_marker is not None else snapshot_generation
        )
        if self._generation != expected_generation:
            raise _GenerationChanged(
                f"Child server '{self.name}' changed connection generation "
                "before a request was sent"
            )
        if before_send is not None:
            before_send(snapshot_generation, snapshot_secret)
        return self._pick_session()

    async def _send_request(
        self,
        session: Any,
        request: Any,
        result_type: Any,
        ask: Callable[[], Awaitable[None]] | None = None,
    ) -> Any:
        """Send one request and retain its slot when the caller detaches.

        ``ask`` raises when the child may not be used any more; it runs before each send.
        """
        self._in_flight += 1

        async def asked_and_sent() -> Any:
            if ask is not None:
                await ask()
            return await session.send_request(request, result_type)

        inner = asyncio.ensure_future(asked_and_sent())
        inner.add_done_callback(self._finish_call)
        try:
            if self.call_timeout > 0:
                return await asyncio.wait_for(
                    asyncio.shield(inner), timeout=self.call_timeout
                )
            return await asyncio.shield(inner)
        except TimeoutError:
            self.breaker.record_failure()
            self._record("timeout")
            self._abandoned.add(inner)
            raise MCPChildCallTimeoutError(
                self.name,
                f"MCP request on child server '{self.name}' did not answer "
                f"within {self.call_timeout}s; the request was detached and "
                "its slot is held until the child finishes.",
            ) from None

    # ------------------------------------------------------------------
    # Health surface
    # ------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """Machine-readable per-child health snapshot."""
        return {
            "server": self.name,
            "state": self.state,
            "restart_count": self.restart_count,
            "breaker": self.breaker.state,
            "sessions": len(self._sessions),
            "max_concurrency": self.max_concurrency,
            "in_flight": self._in_flight,
            "queued": self._queued,
        }


__all__ = [
    "ChildCircuitBreaker",
    "ChildRuntime",
    "MCPChildBusyError",
    "MCPChildCallTimeoutError",
    "MCPChildCircuitOpenError",
    "MCPChildError",
    "MCPChildUnavailableError",
    "TRANSPORT_EXCEPTIONS",
    "is_session_dead",
]
