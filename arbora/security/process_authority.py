"""The host's process authority: the ``authority`` field of ``HostContext`` (ARBORA-HOST-R039.9).

The process mints one verified graph session and renews its credential lease on
a supervisor thread. This object owns that session slot, the renewal lock, the
stop event and the supervisor thread, so two hosts hold two separate
authorities and no module holds any of them.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from typing import Any

from arbora.core.settings import RuntimeConfig
from arbora.security.actor_context import LeaseState
from arbora.security.key_cache import JwksCache
from arbora.security.run_token import RunTokenSigner, token_secret_from_config

__all__ = ["LeaseRenewalAuthority", "ProcessAuthority"]


def _keys_or_new(keys: JwksCache | None, config: RuntimeConfig) -> JwksCache:
    return keys if keys is not None else JwksCache(config)


class LeaseRenewalAuthority:
    """The renewing hook a long pass holds, backed by the session credential lease.

    ARBORA-FLEET-R041.20.1: :class:`~arbora.fleet.onboarding.FleetOnboarding`
    renews its authority between imports; this hook speaks that protocol
    (``near_expiry()`` and ``async renew()``) over the process session's
    credential lease. ``near_expiry`` ticks the lease through its single
    clock and reports any state that is not ``Live``; a session holding no
    lease never nears expiry. ``renew`` drives one renewal through the
    injected renewer — the host's own refresh path — off the event loop,
    and never replaces the captured session. A terminal lease is refused by
    the renewer, which fails closed naming its state.
    """

    __slots__ = ("_renew", "session")

    def __init__(self, session: Any, renew: Callable[[], Any]) -> None:
        #: The session whose actor credential lease the pass renews.
        self.session = session
        #: Drives one renewal of the session's lease on the host's refresh path.
        self._renew = renew

    @property
    def credential_lease(self) -> Any:
        """The session actor's credential lease, or ``None``."""
        return getattr(getattr(self.session, "actor", None), "credential_lease", None)

    def near_expiry(self) -> bool:
        """Whether the lease has left ``Live``; a session with no lease never does."""
        lease = self.credential_lease
        if lease is None:
            return False
        lease.tick()
        return lease.state is not LeaseState.LIVE

    async def renew(self) -> None:
        """Renew the session's lease once, off the event loop."""
        await asyncio.to_thread(self._renew)


class ProcessAuthority:
    """The process's session slot and its renewal supervisor state.

    The session slot is bound only on the stdio transport; a network request
    never falls back to it. ``refresh_lock`` serializes renewals of the one
    credential lease, ``stop`` ends the supervisor loop and every wait that
    must yield to shutdown. ``signer`` mints and validates this host's run tokens.
    """

    __slots__ = (
        "_lock",
        "config",
        "_door_session",
        "_session",
        "_thread",
        "keys",
        "refresh_lock",
        "signer",
        "stop",
    )

    def __init__(
        self,
        keys: JwksCache | None = None,
        token_secret: Callable[[], str | None] = token_secret_from_config,
        *,
        config: RuntimeConfig,
    ) -> None:
        #: The host's settings view; renewal reads its identity settings from it.
        self.config = config
        #: The host's key cache; boot and renewal validate the process token against it.
        self.keys = _keys_or_new(keys, self.config)
        self.signer = RunTokenSigner(token_secret)
        self._lock = threading.Lock()
        self._session: Any = None
        self._door_session: Any = None
        self._thread: threading.Thread | None = None
        self.refresh_lock = threading.Lock()
        self.stop = threading.Event()

    def session(self) -> Any:
        """The bound process session, or ``None`` when none is bound."""
        with self._lock:
            return self._session

    def door_session(self) -> Any:
        """The door's own session on every transport, for the door's reads only.

        Unlike :meth:`session` this slot is bound on a network transport too. It
        is never a request identity: only the door's own scoped reads take it
        (ARBORA-OPS-R021.4.5.1.2.1), and the identity broker compares its credential
        with it (ARBORA-IDENTITY-R026.9). No request path falls back to it.
        """
        with self._lock:
            return self._door_session

    def bind_door_session(self, session: Any) -> None:
        """Bind (or with ``None`` clear) the door's own session."""
        with self._lock:
            self._door_session = session

    def bind_session(self, session: Any) -> None:
        """Bind (or with ``None`` clear) the process session."""
        with self._lock:
            self._session = session

    def bind_thread(self, thread: threading.Thread) -> None:
        """Record the supervisor thread that renews this authority."""
        with self._lock:
            self._thread = thread

    def take_thread(self) -> threading.Thread | None:
        """Hand back the supervisor thread and forget it."""
        with self._lock:
            thread, self._thread = self._thread, None
            return thread
