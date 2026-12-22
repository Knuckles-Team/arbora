"""The ``arbora-production-ops`` entry point: the host the one-shot operations run under.

The deployment unit declares what a one-shot operation needs (``OneShotHost``); this process
is its own composition root, so it mints the verified process session, owns its engine and
passes both down (ARBORA-HOST-R038.2).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from arbora.access.action_policy import ActionPolicies
from arbora.core.settings import RuntimeConfig
from arbora.deployment import production_ops
from arbora.security.key_cache import JwksCache

__all__ = ["ProcessHost", "main"]


class ProcessHost:
    """The process session and engine of one one-shot command."""

    @contextmanager
    def open(self) -> Iterator[tuple[Any, Any]]:
        # ``runtime`` binds bootstrap's host slots on import; import it first.
        from arbora.mcp_server import bootstrap, runtime

        # runtime re-exports bootstrap's exports as module globals at import time, which
        # mypy cannot see; the session minter is therefore reached through the module object.
        bound_runtime: Any = runtime
        from arbora.mcp_server.served_engine import EngineHandles
        from arbora.security.actor_context import use_actor
        from arbora.security.session import use_session

        session = bound_runtime._mint_process_session(
            "http", JwksCache(config := RuntimeConfig()), config
        )
        with use_actor(session.actor), use_session(session):
            engine = EngineHandles(config=config).served()
            bootstrap._wait_for_engine_materialization(engine)
            yield session, engine

    def renewer(self, session: Any) -> Callable[[], Any]:
        """The drive that renews the one-shot process credential once (R041.20.1).

        The one-shot process runs no supervisor thread, so a long onboarding
        pass drives its own renewal through the same refresh path the serving
        process uses.
        """

        from arbora.mcp_server import bootstrap
        from arbora.security.process_authority import ProcessAuthority

        config = RuntimeConfig()
        authority = ProcessAuthority(JwksCache(config), config=config)
        return lambda: bootstrap._refresh_process_authority(authority, session)

    def action_policies(self, session: Any) -> ActionPolicies:
        """The command's policy gates; a held action waits in the served inbox."""

        from arbora.mcp_server.action_approval_binding import one_shot_action_policies
        from arbora.mcp_server.served_engine import EngineHandles

        config = RuntimeConfig()
        return one_shot_action_policies(
            session, EngineHandles(config=config).pool(), config
        )


def main(argv: list[str] | None = None) -> int:
    return production_ops.main(argv, host=ProcessHost())


if __name__ == "__main__":
    raise SystemExit(main())
