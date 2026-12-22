"""The approver of a general tool reads what the call acts on (ARBORA-OPS-R918.28)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.access.shown_arguments import shown_plan_arguments
from arbora.access.shown_targets import _TARGETS
from arbora.api.invoke.pipeline import OperationRefused
from arbora.fleet.asked_calls import shown_target

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.28")

SECRET = "hunter2-hunter2"  # sanitizer:ignore - synthetic
SUBMIT = {"doctype": "Payment Entry", "name": "PE-1", "note": SECRET}


def _read(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    params = {"server": "books", "tool": tool, "arguments": arguments}
    fixed = shown_target(tool, arguments)
    return dict(json.loads(shown_plan_arguments("fleet.call", params, None, fixed)))


@pytest.mark.parametrize(
    "tool", ["erpnext_submit_document", "books-mcp__ERPNext-Submit-Document"]
)
def test_the_request_names_the_document_and_masks_the_rest(tool: str) -> None:
    shown = _read(tool, SUBMIT)
    assert shown["arguments.doctype"] == "Payment Entry"
    assert shown["arguments.name"] == "PE-1"
    assert shown["arguments.note"] == "[NOT_SHOWN]"
    assert "target is not shown" not in shown["note"]
    assert SECRET not in str(shown)


@pytest.mark.parametrize("tool", sorted(_TARGETS))
def test_a_call_that_hides_its_target_is_refused(tool: str) -> None:
    given = dict.fromkeys(_TARGETS[tool], "a")
    assert {name for name, _ in shown_target(tool, given)} == set(given)
    for name in given:
        for hidden in (None, "", 7, ["a"], "a" * 141, "a\nb", "a\u202eb"):
            with pytest.raises(OperationRefused) as refused:
                shown_target(tool, {**given, name: hidden})
            assert refused.value.details["field"] == f"arguments.{name}"
    with pytest.raises(OperationRefused):
        shown_target(tool, None)


def test_another_tool_needs_no_listed_argument() -> None:
    assert shown_target("mail_send", None) == frozenset()
    assert "target is not shown" in _read("mail_send", {"to": "x"})["note"]
