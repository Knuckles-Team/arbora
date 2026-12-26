"""The runtime health core reports bound probes and fails closed without them."""

from __future__ import annotations

import pytest

from arbora.observability import runtime_health as rh
from arbora.observability.state import build_health_state


@pytest.fixture
def health():
    rh._FLEET_SUPERVISION_CACHE.invalidate()
    yield build_health_state()
    rh._FLEET_SUPERVISION_CACHE.invalidate()


def _check(report, name):
    return next(check for check in report["checks"] if check["name"] == name)


@pytest.mark.spec("ARBORA-HOST-R008.1004")
def test_unbound_mandatory_probes_make_the_process_not_ready(health):
    report = rh.collect_health(health)
    assert _check(report, "engine")["status"] == "unhealthy"
    assert _check(report, "kg_mirrors")["status"] == "not_configured"
    assert not rh.is_overall_healthy(report)


def test_bound_probes_receive_the_readiness_session_and_decide_readiness(health):
    seen = []

    def probe(session):
        seen.append(session)
        return {"status": "ok"}

    health.probes.bind("engine", probe)
    health.probes.bind("fleet_supervision", probe)
    owner = rh.claim_readiness_authority(health, "session-1")
    try:
        report = rh.collect_health(health)
    finally:
        assert rh.release_readiness_authority(health, owner)
    assert rh.is_overall_healthy(report)
    assert set(seen) == {"session-1"}


@pytest.mark.parametrize("failure", [RuntimeError("down"), None])
@pytest.mark.spec("ARBORA-HOST-R008.1007")
def test_a_failing_probe_is_unhealthy_with_its_reason(failure, health):
    def probe(_session):
        if failure is not None:
            raise failure
        return {"status": "unhealthy", "reason": "engine unreachable"}

    health.probes.bind("engine", probe)
    check = _check(rh.collect_health(health), "engine")
    assert check["status"] == "unhealthy"
    assert check["reason"]


@pytest.mark.spec("ARBORA-HOST-R008.1007.1")
def test_the_health_collection_wall_is_the_slowest_probe_not_the_sum(health):
    """Two bound probes rendezvous on a barrier; only a concurrent collection
    passes both through. A collection that waits each probe's bound in turn
    serialises the pool: the first probe times out on the barrier and reports
    unhealthy, and the wall-clock cost becomes the sum of the waits."""
    import threading

    barrier = threading.Barrier(2, timeout=5)

    def rendezvous(_session):
        barrier.wait()
        return {"status": "ok"}

    health.probes.bind("engine", rendezvous)
    health.probes.bind("source_provenance", rendezvous)
    report = rh.collect_health(health)
    assert _check(report, "engine")["status"] == "ok"
    assert _check(report, "source_provenance")["status"] == "ok"


def test_readiness_authority_has_one_owner(health):
    owner = rh.claim_readiness_authority(health, "s")
    try:
        with pytest.raises(RuntimeError):
            rh.claim_readiness_authority(health, "other")
        assert not rh.release_readiness_authority(health, object())
    finally:
        assert rh.release_readiness_authority(health, owner)


@pytest.mark.spec("ARBORA-IDENTITY-R027.5")
def test_readiness_reason_follows_lease_state_with_no_separate_global(health):
    from arbora.observability import runtime_health
    from arbora.security.actor_context import CredentialLease, LeaseEvent, LeaseState

    assert not hasattr(runtime_health, "_PROCESS_AUTHORITY_FAILURE")
    assert not hasattr(runtime_health, "record_process_authority_failure")

    issued = 1_800_000_000.0
    lease = CredentialLease(int(issued) + 300, issued_at=issued)
    health.lease.set(lease)
    try:
        seen = {lease.state: runtime_health.readiness_reason(health)}
        steps = [
            (LeaseEvent.TICK, issued + 150, {}),
            (LeaseEvent.RENEW_START, issued + 150, {}),
            (LeaseEvent.IDP_ERR, issued + 151, {"code": "acquisition_failed"}),
            (LeaseEvent.TICK, issued + 300, {}),
        ]
        for event, now, extra in steps:
            lease.apply(event, now, **extra)
            seen[lease.state] = runtime_health.readiness_reason(health)
        assert seen == {
            LeaseState.LIVE: None,
            LeaseState.RENEW_DUE: None,
            LeaseState.RENEWING: None,
            LeaseState.DEGRADED: "process_authority_acquisition_failed",
            LeaseState.EXPIRED: "process_authority_acquisition_failed",
        }
        lease.apply(LeaseEvent.IDENTITY_CHANGED, issued + 301, code="roles_revoked")
        assert (
            runtime_health.readiness_reason(health) == "process_authority_roles_revoked"
        )

        # A code outside the closed vocabulary never reaches the route.
        other = CredentialLease(int(issued) + 300, issued_at=issued)
        other.revoke("free text from somewhere")
        health.lease.set(other)
        assert (
            runtime_health.readiness_reason(health)
            == "process_authority_renewal_failed"
        )
    finally:
        health.lease.set(None)
    assert runtime_health.readiness_reason(health) is None


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-HOST-R008.1007.1")
async def test_a_collection_past_the_route_wall_reports_itself_unhealthy(
    monkeypatch: pytest.MonkeyPatch, health
) -> None:
    """A collection unfinished at the route's wall reports itself truthfully
    instead of holding the route."""
    import time

    def overrunning(_health):
        time.sleep(1.0)
        return {"status": "healthy", "checks": [], "generated_at": "x"}

    monkeypatch.setattr(rh, "collect_health", overrunning)
    monkeypatch.setattr(rh, "COLLECTION_WALL_TIMEOUT_S", 0.05)
    started = time.monotonic()
    report = await rh.collect_health_async(health)
    assert time.monotonic() - started < 0.9
    assert report["status"] == "unhealthy"
    assert _check(report, "collection")["reason"].endswith("wall bound")


@pytest.mark.spec("ARBORA-HOST-R008.1007.1")
def test_the_readiness_route_answers_within_its_wall_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The served /health/ready answers within its wall bound: an overrunning
    collection reads not_ready, never a hang."""
    import time

    from starlette.testclient import TestClient

    from arbora.mcp_server import runtime
    from arbora.mcp_server.host_context import build_host_context

    def overrunning(_health):
        time.sleep(2.0)
        return {"status": "healthy", "checks": [], "generated_at": "x"}

    monkeypatch.setattr(rh, "collect_health", overrunning)
    monkeypatch.setattr(rh, "COLLECTION_WALL_TIMEOUT_S", 0.25)
    host = build_host_context()
    _args, mcp, _middlewares = runtime._build_server(bootstrap=False, host=host)
    client = TestClient(mcp.http_app())
    started = time.monotonic()
    reply = client.get("/health/ready")
    elapsed = time.monotonic() - started
    assert elapsed < 5.0
    assert reply.status_code == 503
    body = reply.json()
    assert body["status"] == "not_ready"
    assert "collection" in body["failing"]


@pytest.mark.parametrize("name", ["engine", "fleet_supervision", "kg_mirrors"])
@pytest.mark.spec("ARBORA-HOST-R008.1007")
def test_the_report_never_repeats_the_text_of_an_error(name, health):
    """Every signed-in person reads it; an engine refusal names graphs and people."""
    refusal = "usr:ann lacks Write access to graph 'person__ann__notes'"

    def probe(_session):
        raise PermissionError(refusal)

    health.probes.bind(name, probe)
    report = rh.collect_health(health)
    check = _check(report, name)
    assert (check["status"], check["reason"]) == (
        "unhealthy",
        "probe raised PermissionError",
    )
    assert "ann" not in str(report)


@pytest.mark.spec("ARBORA-HOST-R008.1007")
def test_a_refresh_in_the_background_keeps_the_text_to_itself(health, monkeypatch):
    class Now:
        """A thread that runs at once."""

        def __init__(self, *, target, **_):
            self.start = target

    def compute():
        raise PermissionError("graph 'person__ann__notes'")

    monkeypatch.setattr(rh.threading, "Thread", Now)
    cache = rh._FleetSupervisionCache(ttl_s=60.0, max_staleness_s=120.0)
    cache._refresh_in_background(compute)
    assert cache._result["reason"] == "background refresh raised PermissionError"


#: What each route that needs no sign-in may answer. A new field is a decision about
#: what a stranger reads: names and fixed codes, never records, graphs or people.
OPEN_ROUTES = {
    "/health": {"status"},
    "/health/ready": {
        "status",
        "failing",
        "reason",
        "approval_seed",
        "not_served",
        "identity",
        "publications",
        "start",
        "catalog",
        "fleet",
        "sign_in",
    },
    "/health/subsystems": {"status", "subsystems", "side_records"},
}


def _raising(_session):
    raise PermissionError("usr:ann may not write graph 'person__ann__notes'")


def _telling(_session):
    text = "graph 'person__ann__notes'"
    return {"status": "unhealthy", "reason": text, "detail": {"graph": text}}


@pytest.mark.parametrize("probe", [_raising, _telling])
@pytest.mark.spec("ARBORA-HOST-R008.1007")
def test_a_route_without_sign_in_answers_fixed_fields_only(probe):
    from starlette.testclient import TestClient

    from arbora.mcp_server import runtime
    from arbora.mcp_server.host_context import build_host_context

    rh._FLEET_SUPERVISION_CACHE.invalidate()
    host = build_host_context()
    _args, mcp, _middlewares = runtime._build_server(bootstrap=False, host=host)
    for name, _check_of in rh._CHECKS:
        host.observability.health.probes.bind(name, probe)
    client = TestClient(mcp.http_app())
    try:
        for path, fields in OPEN_ROUTES.items():
            reply = client.get(path)
            assert set(reply.json()) <= fields, path
            assert "ann" not in reply.text, path
        assert "engine" in client.get("/health/ready").json()["failing"]
    finally:
        rh._FLEET_SUPERVISION_CACHE.invalidate()
