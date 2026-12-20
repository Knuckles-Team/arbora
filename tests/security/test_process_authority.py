"""Two process authorities hold separate sessions and stop events (ARBORA-HOST-R039.9)."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.ecosystem import ard_signing
from arbora.mcp_server import bootstrap, runtime
from arbora.mcp_server.host_context import build_host_context
from arbora.mcp_server.served_engine import EngineHandles, ServedEngine
from arbora.security import request_identity, run_token
from arbora.security.actor_context import CredentialLease, LeaseState
from arbora.security.process_authority import LeaseRenewalAuthority, ProcessAuthority


@pytest.mark.spec("ARBORA-HOST-R039.9")
def test_two_authorities_hold_separate_sessions_and_stop_events() -> None:
    first, second = (
        ProcessAuthority(config=RuntimeConfig()),
        ProcessAuthority(config=RuntimeConfig()),
    )
    first.bind_session("session-one")
    assert first.session() == "session-one"
    assert second.session() is None
    assert first.stop is not second.stop
    assert first.refresh_lock is not second.refresh_lock
    first.stop.set()
    assert not second.stop.is_set()
    thread = threading.Thread(target=lambda: None)
    first.bind_thread(thread)
    assert second.take_thread() is None
    assert first.take_thread() is thread
    assert first.take_thread() is None
    assert build_host_context().authority is not build_host_context().authority


@pytest.mark.spec("ARBORA-HOST-R039.9")
def test_the_host_authority_is_the_tool_table_authority() -> None:
    host = build_host_context()
    assert host.authority is host.caches.tools.authority
    host.authority.bind_session("bound")
    handles = EngineHandles(
        lambda: object(), host.authority.session, config=RuntimeConfig()
    )
    assert handles.served().process_session() == "bound"


@pytest.mark.spec("ARBORA-HOST-R039.9")
def test_no_module_holds_process_authority_state() -> None:
    for module, names in (
        (runtime, ("_PROCESS_SESSION", "_PROCESS_SESSION_REFRESH_LOCK")),
        (runtime, ("_PROCESS_AUTHORITY_STOP", "_PROCESS_AUTHORITY_THREAD")),
        (bootstrap, ("_process_session", "set_process_session")),
        (bootstrap, ("_PROCESS_AUTHORITY_STOP", "_PROCESS_SESSION_REFRESH_LOCK")),
        (request_identity, ("_system_write_session", "_system_write_session_lock")),
        (run_token, ("_EPHEMERAL",)),
        (ard_signing, ("_EPHEMERAL_SEED",)),
    ):
        for name in names:
            assert not hasattr(module, name), f"{module.__name__}.{name}"


@pytest.mark.spec("ARBORA-FLEET-R041.20.1")
def test_lease_authority_renews_a_near_expiry_lease_once() -> None:
    now = time.time()
    # Issued 200 s ago with a 400 s lifetime: the renewal is due right now.
    near = CredentialLease(int(now) + 200, issued_at=now - 200)
    # Issued now with a 400 s lifetime: renewal is due in 200 s.
    live = CredentialLease(int(now) + 400, issued_at=now)
    renewed: list[str] = []

    class Actor:
        def __init__(self, lease: object) -> None:
            self.credential_lease = lease

    class Session:
        def __init__(self, actor: object) -> None:
            self.actor = actor

    hook = LeaseRenewalAuthority(
        Session(Actor(near)), lambda: renewed.append("renewed")
    )
    assert hook.credential_lease is near
    assert hook.near_expiry() is True
    assert near.state is LeaseState.RENEW_DUE
    asyncio.run(hook.renew())
    assert renewed == ["renewed"]

    calm = LeaseRenewalAuthority(Session(Actor(live)), lambda: renewed.append("again"))
    assert calm.near_expiry() is False
    assert live.state is LeaseState.LIVE
    assert renewed == ["renewed"]

    # A session holding no credential lease never nears expiry.
    ownerless = LeaseRenewalAuthority(Session(object()), lambda: renewed.append("none"))
    assert ownerless.credential_lease is None
    assert ownerless.near_expiry() is False
    assert renewed == ["renewed"]


@pytest.mark.spec("ARBORA-HOST-R039.9")
def test_the_authority_and_the_request_path_share_the_host_key_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = build_host_context()
    assert host.authority.keys is host.caches.jwks
    assert build_host_context().authority.keys is not host.authority.keys
    seen: list[object] = []

    async def validate(token: str, *, keys: object, **_kw: object) -> object:
        seen.append(keys)
        return object()

    monkeypatch.setattr(request_identity, "actor_from_bearer_token", validate)
    request_identity.mint_actor_from_token_sync("token", host.authority.keys)
    assert seen == [host.caches.jwks]


@pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
def test_the_door_session_serves_the_door_reads_and_is_no_request_fallback() -> None:
    """A network transport binds the door's own session but never the stdio slot."""
    host = build_host_context()
    host.authority.bind_door_session("door")
    assert host.authority.session() is None
    assert host.authority.door_session() == "door"
    served = ServedEngine(object(), host.authority.session, host.authority.door_session)
    assert served.process_session() is None
    assert served.door_session() == "door"
    assert served.process_read_client("g")._process_session() == "door"
    host.authority.bind_door_session(None)
    assert host.authority.door_session() is None
