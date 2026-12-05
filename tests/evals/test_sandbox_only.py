"""Tasks run only against the no-auth sandbox with fixture connectors (ARBORA-FLEET-R093.3)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import pytest

from arbora.deployment.sandbox import sandbox_health
from arbora.deployment.sandbox_fleet import load_sandbox_profile
from arbora.evals.target import EvalTargetRefused, require_sandbox


class _Harness:
    """The harness start: the guard first, then the model; the model is a call counter."""

    def __init__(self) -> None:
        self.model_calls = 0

    def model(self) -> str:
        self.model_calls += 1
        return "answer"

    def start(self, read_health: Callable[[], Mapping[str, Any]]) -> str:
        require_sandbox(read_health)
        return self.model()


def _unreadable() -> Mapping[str, Any]:
    raise OSError("connection refused")


@pytest.mark.spec("ARBORA-FLEET-R093.3")
@pytest.mark.parametrize(
    ("health", "mode"),
    [
        pytest.param(
            {"mode": "production", "fleet": {"fixture_only": False}},
            "production",
            id="production",
        ),
        pytest.param(
            {"mode": "local", "fleet": {"fixture_only": True}},
            "local",
            id="another-mode",
        ),
        pytest.param(
            {"mode": "sandbox", "fleet": {"fixture_only": False}},
            "sandbox",
            id="live-fleet",
        ),
        pytest.param({"mode": "sandbox"}, "sandbox", id="no-fleet-report"),
        pytest.param(
            {"mode": "sandbox", "fleet": {"fixture_only": "yes"}},
            "sandbox",
            id="not-true",
        ),
        pytest.param({}, "unreported", id="nothing-reported"),
        pytest.param(None, "unreported", id="not-a-mapping"),
    ],
)
def test_a_non_sandbox_target_is_refused_before_any_model_call(
    health: Any, mode: str
) -> None:
    harness = _Harness()
    with pytest.raises(EvalTargetRefused) as refused:
        harness.start(lambda: health)
    assert refused.value.code == "EVAL_TARGET_NOT_SANDBOX"
    assert refused.value.mode == mode
    assert f"mode {mode}" in str(refused.value)
    assert harness.model_calls == 0


@pytest.mark.spec("ARBORA-FLEET-R093.3")
def test_an_unreadable_target_is_refused_and_the_sandbox_health_passes() -> None:
    harness = _Harness()
    with pytest.raises(EvalTargetRefused, match="unreported"):
        harness.start(_unreadable)
    assert harness.model_calls == 0

    health = sandbox_health(load_sandbox_profile())
    assert health["mode"] == "sandbox" and health["fleet"]["fixture_only"] is True
    assert len(health["fleet"]["connectors"]) == 35
    assert harness.start(lambda: health) == "answer"
    assert harness.model_calls == 1
