"""The ``arbora-identity`` composition root: the engine environment of the identity commands.

The identity package never imports a served package (ARBORA-IDENTITY-R021). This module sits
beside the served host, opens the engine client under Arbora's own identity with the rights of
this one command, and hands the command its :class:`~arbora.identity.cli.Environment`.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from functools import partial
from types import MappingProxyType
from typing import Any

from arbora.identity.cli import (
    DEFAULT_OVERLAP_SECONDS,
    OVERLAP_RANGE,
    CommandRefused,
    Environment,
)
from arbora.identity.cli import main as identity_main

#: How long the credential of one run is good for; a person types a password meanwhile.
RUN_SECONDS = 300
ADMIN_SCOPE = "identity:admin"
_AUTHENTICATE_SCOPE = "identity:authenticate"
_RECORD_SCOPE = "security:audit-write"
#: What a command needs beside the administration right. The engine answers ``config.get``
#: for ``identity:authenticate`` only; ``add-approver`` writes an audit event itself,
#: before it changes anything.
_ALSO: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "setup": (_AUTHENTICATE_SCOPE,),
        "transition": (_AUTHENTICATE_SCOPE,),
        "add-approver": (_RECORD_SCOPE,),
    }
)

#: How long one engine call of a host command may take.
HOST_ANSWER_S = 60.0


def _run_scopes(command: str) -> list[str]:
    """The rights of one run of ``command``, and nothing else."""
    return [ADMIN_SCOPE, *_ALSO.get(command, ())]


def _run_claims(session: Any, command: str) -> dict[str, Any]:
    """The claims of one run: the process's identity with the rights of ``command`` only.

    The process itself never holds these rights. Whoever runs a command on the host can
    read the engine secret that signs these claims, so the command asks for no more proof.
    Without credentials (mode ``none``) there is nothing to sign and nothing changes.
    """
    from arbora.security.anonymous import session_context

    claims = dict(session_context(session))
    if claims.get("auth_mode") == "none":
        return claims
    return {**claims, "roles": [], "scopes": _run_scopes(command), "delegation": []}


class _OneRun:
    """The administration port of one run; it refuses once the run is over.

    It connects at the first call, inside the event loop that the run has by then, and
    hands every call that one connection.
    """

    def __init__(
        self,
        admin: Any,
        connect: Callable[[], Awaitable[Any]],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._admin = admin
        self._connect = connect
        self._client: Any = None
        self._clock = clock
        self._ends = clock() + RUN_SECONDS

    async def _connection(self) -> Any:
        if self._clock() >= self._ends:
            raise CommandRefused(
                "RUN_EXPIRED", f"start again; {RUN_SECONDS} s are over"
            )
        if self._client is None:
            self._client = await self._connect()
        return self._client

    async def identity(self, _client: Any, *args: Any, **kwargs: Any) -> Any:
        return await self._admin.identity(await self._connection(), *args, **kwargs)

    async def reached(self, principal: str) -> set[str]:
        return set(await self._admin.reached(principal))

    async def record(self, *args: Any) -> None:
        await self._admin.record(await self._connection(), *args)


def _notify(person: str, text: str) -> bool:
    """One message over the installation's own messaging; false when it did not leave."""
    from arbora.messaging.service import reach_user_sync

    return bool(
        reach_user_sync(
            text, user_id=person, source="arbora-identity", reason="host command"
        ).success
    )


async def _broker_principal(config: Any, keys: Any, session: Any) -> str | None:
    """The principal of the verified broker credential, or ``None`` without a broker."""
    from arbora.identity.ports import identity_broker

    broker = identity_broker(config, keys, lambda: session)
    return None if broker is None else str((await broker())["principal"])


def _advice(command: str, config: Any) -> Any:
    """What the setup says about the own clients at the provider; nothing elsewhere."""
    from arbora.identity.provider_check import check_own_clients

    return check_own_clients(config) if command == "setup" else ()


def command_environment(command: str) -> Environment:
    """The composition-owned engine client with the credential of this one run."""
    from arbora.api.ops.registry_factory import get_registry
    from arbora.core.settings import RuntimeConfig, load_config
    from arbora.identity.installation import configured_plan
    from arbora.identity.ports import (
        ending_tokens,
        engine_identity_admin,
        token_cutoffs,
    )
    from arbora.identity.provider_check import check_provider
    from arbora.mcp_server import bootstrap
    from arbora.mcp_server.served_engine import EngineHandles
    from arbora.security.anonymous import session_context
    from arbora.security.auth import fetch_jwks
    from arbora.security.key_cache import JwksCache

    # The command reads the installation's own config.json, like the service it serves.
    load_config()
    # This one-shot CLI is its own composition root and owns its key cache.
    runtime_config = RuntimeConfig()
    keys = JwksCache(runtime_config)
    # A missing audience would end the next line without a word about its reason.
    advice = _advice(command, runtime_config)
    session = bootstrap._mint_process_session("http", keys, runtime_config)
    # This one-shot CLI is its own composition root and owns its engine.
    handles = EngineHandles(config=runtime_config)
    bootstrap._wait_for_engine_materialization(handles.served())
    overlap = int(
        getattr(runtime_config, "identity_issuer_key_overlap_seconds", 0) or 0
    )
    low, high = OVERLAP_RANGE
    return Environment(
        admin=_OneRun(
            ending_tokens(
                engine_identity_admin(str(session.graph), HOST_ANSWER_S),
                token_cutoffs(
                    lambda: handles.connected(session),
                    str(session.graph),
                    lambda: dict(session_context(session)),
                ),
            ),
            lambda: handles.connected(session),
        ),
        client=None,
        notify=_notify,
        claims=_run_claims(session, command),
        overlap_seconds=min(max(overlap or DEFAULT_OVERLAP_SECONDS, low), high),
        broker=lambda: _broker_principal(runtime_config, keys, session),
        ask_provider=partial(
            check_provider,
            runtime_config,
            lambda: fetch_jwks(keys, str(runtime_config.auth_jwt_jwks_uri)),
        ),
        advice=advice,
        plan=lambda: configured_plan(
            runtime_config, str(session.tenant), get_registry()
        ),
    )


def main() -> int:
    """Console entry point of ``arbora-identity``."""
    return identity_main(environment=lambda: command_environment(sys.argv[1]))


def token_command(argv: Sequence[str]) -> int:
    """``arbora token``: a one-shot command that is its own composition root."""
    from arbora.core.settings import RuntimeConfig, load_config
    from arbora.identity.client_enrollment_cli import token_main

    load_config()  # the settings of the installation may be only in its config.json
    return token_main(argv, config=RuntimeConfig())
