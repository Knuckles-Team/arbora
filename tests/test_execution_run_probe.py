"""ARBORA-PTE-R008: the code step capability is probed once and reported.

T-008: the ``code_step`` runtime-health check carries ``execution.run``'s
availability from one probe of the harness sandbox layers: available when
nothing is missing, otherwise ``UNAVAILABLE`` naming each missing layer. The
check is informational and never fails liveness; a probe that raises is never
available; the probe runs once however often health is read.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from arbora.execution.code_step_probe import CodeStepCapability
from arbora.observability import runtime_health
from arbora.observability.state import build_health_state

pytestmark = pytest.mark.spec("ARBORA-PTE-R008")


def _counting(missing: Sequence[str]) -> tuple[list[int], CodeStepCapability]:
    calls: list[int] = []

    def probe() -> Sequence[str]:
        calls.append(1)
        return missing

    return calls, CodeStepCapability(probe)


def _code_step_check(capability: CodeStepCapability) -> dict[str, object]:
    health = build_health_state()
    health.probes.bind("code_step", capability.check)
    report = runtime_health.collect_health(health)
    check = next(c for c in report["checks"] if c["name"] == "code_step")
    assert "code_step" not in runtime_health.failing_checks(report)
    return {key: value for key, value in check.items() if key != "latency_ms"}


def test_a_missing_namespace_reports_execution_run_unavailable_once_probed() -> None:
    calls, capability = _counting(("netns",))
    first = _code_step_check(capability)
    second = _code_step_check(capability)
    assert first == second
    assert first["status"] == "degraded"
    assert first["detail"] == {
        "operation": "execution.run",
        "state": "UNAVAILABLE",
        "layers": ["netns"],
    }
    assert "netns" in str(first["reason"])
    assert calls == [1]


def test_every_layer_present_reports_execution_run_available() -> None:
    _, capability = _counting(())
    check = _code_step_check(capability)
    assert check["status"] == "ok"
    assert check["detail"] == {"operation": "execution.run", "state": "available"}


def test_a_probe_that_raises_is_never_available() -> None:
    def broken() -> Sequence[str]:
        raise OSError("launcher vanished")

    check = _code_step_check(CodeStepCapability(broken))
    assert check["status"] == "degraded"
    detail = check["detail"]
    assert isinstance(detail, dict)
    assert detail["layers"] == ["probe:OSError"]
