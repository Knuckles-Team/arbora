"""A refused approval seed is visible in readiness (ARBORA-OPS-R918.8.2)."""

from __future__ import annotations

import pytest

from arbora.mcp_server.approval_seed import approval_seed_probe
from arbora.observability.runtime_health import (
    READINESS_ESSENTIAL,
    approval_seed_state,
    failing_checks,
)
from tests.api.approval_support import EngineLeases, approval_check, no_gate


def _report(seeded: dict) -> dict:
    return {"checks": [approval_seed_probe(seeded)()]}


@pytest.mark.spec("ARBORA-OPS-R918.8.2")
def test_a_seeded_store_reads_seeded_and_does_not_fail_readiness() -> None:
    report = _report({"seeded": True, "written": 3, "kept": 1, "retry": False})
    assert approval_seed_state(report) == "seeded"
    assert failing_checks(report) == []


@pytest.mark.spec("ARBORA-OPS-R918.8.2")
def test_a_refused_seed_reads_retry_and_fails_readiness() -> None:
    report = _report({"seeded": False, "written": 0, "kept": 0, "retry": True})
    assert "approval_seed" in READINESS_ESSENTIAL
    assert approval_seed_state(report) == "retry"
    assert failing_checks(report) == ["approval_seed"]


@pytest.mark.spec("ARBORA-OPS-R918.8.2")
def test_an_unseeded_answer_without_retry_reads_failed() -> None:
    report = _report({"seeded": False, "written": 0, "kept": 0, "retry": False})
    assert approval_seed_state(report) == "failed"
    assert failing_checks(report) == ["approval_seed"]


@pytest.mark.spec("ARBORA-OPS-R918.8.2")
def test_an_engine_without_graphs_seeds_nothing_and_is_not_configured() -> None:
    report = _report({"seeded": False, "written": 0, "kept": 0})
    assert report["checks"][0]["status"] == "not_configured"
    assert approval_seed_state(report) is None
    assert failing_checks(report) == []


@pytest.mark.spec("ARBORA-OPS-R918.15")
@pytest.mark.parametrize(
    ("people", "warned"),
    [({"kc:owner": ()}, True), ({"kc:owner": ("operator",)}, False)],
)
def test_the_start_names_the_missing_step_when_nobody_can_approve(
    people: dict, warned: bool, caplog: pytest.LogCaptureFixture
) -> None:
    from types import SimpleNamespace

    from arbora.mcp_server.approval_seed import report_missing_approver

    check = approval_check(EngineLeases(lambda: 0), people, gate=no_gate)
    invocation = SimpleNamespace(services=SimpleNamespace(approvals=check.host))
    session = SimpleNamespace(
        actor=None, engine_verified_context=lambda: {"tenant": "tenant:one"}
    )
    with caplog.at_level("WARNING", logger="arbora.mcp_server.approval_seed"):
        report_missing_approver(session, invocation)
    assert bool(caplog.records) is warned
    if warned:
        assert "arbora-identity add-approver" in caplog.text
        assert "approver_absent" in caplog.text
