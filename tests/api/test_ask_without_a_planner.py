"""A free question without a planner model is refused by name (ARBORA-OPS-R855.7)."""

from __future__ import annotations

from typing import Any

import pytest

from tests.api import _served_support as support
from tests.api.test_query_served import _caller, stack  # noqa: F401
from tests.test_served_operation_api import _call, served  # noqa: F401

QUESTION = "Which business services depend on retired technology?"
RIGHTS = ("mcp:discover", "query:nl")


@pytest.mark.spec("ARBORA-OPS-R855.7")
def test_a_question_without_a_planner_is_refused_and_says_what_to_configure(
    stack: dict[str, Any],  # noqa: F811
    served: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from medulla import EngineResponseError

    app, client = served
    engine = support.RecordingEngine()

    def unconfigured(_params: Any, _principal: str) -> Any:
        raise EngineResponseError("NL_PLANNER_UNCONFIGURED", "no planner")

    support.route_methods(
        client,
        {"NlQuery": engine.record("NlQuery", unconfigured)},
        monkeypatch,
        {"fixture-verified": _caller(*RIGHTS)},
    )
    monkeypatch.setattr(support, "person", lambda *_a, **_k: _caller(*RIGHTS))
    ask = support.McpAsk(stack["invocation"], monkeypatch)
    asked = ask("ask", "", {}, intent=QUESTION)
    direct = _call(app, "query.nl", {"text": QUESTION}).json()
    for refused in (asked, direct):
        assert refused["ok"] is False, refused
        assert refused["error"]["code"] == "UNAVAILABLE", refused
        assert refused["error"]["details"]["reason"] == "nl_planner_unconfigured"
        assert "MEDULLA_NL_ENDPOINT" in refused["error"]["details"]["next_step"]
    # The planner was asked, and nothing else answered in its place.
    assert {name for name, *_ in engine.calls} == {"NlQuery"}
